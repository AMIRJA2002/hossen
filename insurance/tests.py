import io
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook

from .models import AuditEvent, Company, Conflict, Contact, Employee, InsuranceCompany, MessageLog, Submission
from .services import validators as v

PDF = b"%PDF-1.4\n%test\n"


def make_national_code(prefix9):
    total = sum(int(prefix9[i]) * (10 - i) for i in range(9)) % 11
    check = total if total < 2 else 11 - total
    return prefix9 + str(check)


def make_iban(bban22):
    check = 98 - int(bban22 + "1827" + "00") % 97
    return f"IR{check:02d}{bban22}"


def xlsx(rows, headers=("کد ملی", "نام", "نام خانوادگی", "کد پرسنلی", "شماره شبا", "موبایل")):
    wb = Workbook()
    ws = wb.active
    ws.append(list(headers))
    for r in rows:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


NC1, NC2, NC3 = make_national_code("001234567"), make_national_code("112233445"), make_national_code("223344556")
IBAN1, IBAN2, IBAN3 = make_iban("0540102680020817909002"), make_iban("0170000000123456789001"), make_iban("0120000000000000000003")


class ValidatorTests(TestCase):
    def test_national_code(self):
        self.assertTrue(v.is_valid_national_code(NC1))
        self.assertFalse(v.is_valid_national_code("1111111111"))
        self.assertFalse(v.is_valid_national_code(NC1[:9] + str((int(NC1[9]) + 1) % 10)))
        self.assertEqual(v.normalize_national_code(float(int(NC1))), NC1)  # صفر ابتدایی حذف‌شده در اکسل
        self.assertEqual(v.normalize_national_code("۰۰۱۲۳۴۵۶۷" + NC1[9]), NC1)

    def test_iban(self):
        self.assertTrue(v.is_valid_iban(IBAN1))
        self.assertEqual(v.normalize_iban(IBAN1[2:]), IBAN1)
        self.assertFalse(v.is_valid_iban("IR000000000000000000000000"))


@override_settings(EITAA={"TOKEN": "", "BASE_URL": "http://x", "TIMEOUT": 1})
class FlowTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media = tempfile.mkdtemp()
        cls._override = override_settings(MEDIA_ROOT=cls._media)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        shutil.rmtree(cls._media, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.user = get_user_model().objects.create_user("op", password="pass12345")
        self.client.force_login(self.user)
        self.a = Company.objects.create(name="شرکت الف", code="A")
        self.b = Company.objects.create(name="شرکت ب", code="B")
        Contact.objects.create(company=self.a, title="رابط الف", eitaa_id="a_chat")
        Contact.objects.create(company=self.b, title="رابط ب", eitaa_id="b_chat")
        self.ins = InsuranceCompany.objects.create(name="بیمه نمونه", code="INS", is_default=True)
        Contact.objects.create(insurer=self.ins, title="کارشناس بیمه", eitaa_id="ins_chat")

    def upload(self, company, rows, kind="new", pdf=True):
        data = {
            "company": company.pk, "kind": kind,
            "excel_file": SimpleUploadedFile("list.xlsx", xlsx(rows)),
        }
        if pdf:
            data["letter_file"] = SimpleUploadedFile("letter.pdf", PDF)
        resp = self.client.post(reverse("insurance:submission_upload"), data)
        return resp, Submission.objects.order_by("-pk").first()

    def test_pdf_required(self):
        resp, sub = self.upload(self.a, [(NC1, "علی", "رضایی", "1", IBAN1, "")], pdf=False)
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(sub)

    def test_invalid_rows_notify_company(self):
        _, sub = self.upload(self.a, [
            (NC1, "علی", "رضایی", "1", IBAN1, "09121234567"),
            ("123", "حسن", "", "x1", "IR12", ""),
            (NC1, "تکرار", "تکرار", "2", IBAN2, ""),
        ])
        self.assertEqual(sub.status, Submission.Status.INVALID)
        self.assertEqual(sub.error_rows, 2)
        keys = list(sub.messages.values_list("template_key", flat=True).order_by("pk"))
        self.assertEqual(keys, ["received", "invalid"])
        text = sub.messages.get(template_key="invalid").text
        self.assertIn("سطر 3", text)
        self.assertIn("کد ملی", text)
        self.assertTrue(all(m.status == MessageLog.Status.SIMULATED for m in sub.messages.all()))

    def test_valid_send_and_cross_company_conflict(self):
        _, s1 = self.upload(self.a, [(NC1, "علی", "رضایی", "1", IBAN1, ""), (NC2, "مریم", "احمدی", "2", IBAN2, "")])
        self.assertEqual(s1.status, Submission.Status.VALID)

        # شرکت ب همان کد ملی را در حالی که لیست الف باز است می‌فرستد → تداخل
        _, s2 = self.upload(self.b, [(NC1, "علی", "رضایی", "9", IBAN1, ""), (NC3, "رضا", "کریمی", "3", IBAN3, "")])
        self.assertEqual(s2.status, Submission.Status.CONFLICT)
        conflict = s2.conflicts.get()
        self.assertEqual(conflict.other_company, self.a)

        # ارسال لیست الف به بیمه
        self.client.post(reverse("insurance:submission_action", args=[s1.pk, "send"]), {"insurer": self.ins.pk})
        s1.refresh_from_db()
        self.assertEqual(s1.status, Submission.Status.SENT)
        self.assertTrue(s1.sent_file)
        self.assertEqual(Employee.objects.get(national_code=NC1).company, self.a)
        self.assertTrue(s1.messages.filter(template_key="to_insurer", recipient_id="ins_chat").exists())
        self.assertTrue(s1.messages.filter(template_key="forwarded").exists())

        # حالا تداخل لیست ب با «کارمند فعال شرکت الف» است
        s2.refresh_from_db()
        self.assertEqual(s2.status, Submission.Status.CONFLICT)
        conflict = s2.conflicts.get(status=Conflict.Status.OPEN)
        self.assertIsNotNone(conflict.employee)

        # انتقال به شرکت ب
        self.client.post(reverse("insurance:conflict_resolve", args=[conflict.pk]), {"action": "transfer"})
        s2.refresh_from_db()
        self.assertEqual(s2.status, Submission.Status.VALID)
        self.assertEqual(Employee.objects.get(national_code=NC1).status, Employee.Status.REMOVED)

        self.client.post(reverse("insurance:submission_action", args=[s2.pk, "send"]), {"insurer": self.ins.pk})
        emp = Employee.objects.get(national_code=NC1)
        self.assertEqual((emp.company, emp.status), (self.b, Employee.Status.ACTIVE))
        self.assertTrue(AuditEvent.objects.filter(action=AuditEvent.Action.CONFLICT_RESOLVED).exists())

    def test_reject_conflict_excludes_row(self):
        _, s1 = self.upload(self.a, [(NC1, "علی", "رضایی", "1", IBAN1, "")])
        _, s2 = self.upload(self.b, [(NC1, "علی", "رضایی", "1", IBAN1, ""), (NC2, "مریم", "احمدی", "2", IBAN2, "")])
        c = s2.conflicts.get()
        self.client.post(reverse("insurance:conflict_resolve", args=[c.pk]), {"action": "reject"})
        s2.refresh_from_db()
        self.assertEqual((s2.status, s2.valid_rows, s2.excluded_rows), (Submission.Status.VALID, 1, 1))

    def test_decrease(self):
        _, s1 = self.upload(self.a, [(NC1, "علی", "رضایی", "1", IBAN1, "")])
        self.client.post(reverse("insurance:submission_action", args=[s1.pk, "send"]), {"insurer": self.ins.pk})
        _, s2 = self.upload(self.a, [(NC1, "", "", "", "", "")], kind="decrease")
        self.assertEqual(s2.status, Submission.Status.VALID)
        self.client.post(reverse("insurance:submission_action", args=[s2.pk, "send"]), {"insurer": self.ins.pk})
        self.assertEqual(Employee.objects.get(national_code=NC1).status, Employee.Status.REMOVED)

    def test_pages_render(self):
        _, s1 = self.upload(self.a, [(NC1, "علی", "رضایی", "1", IBAN1, "")])
        _, s2 = self.upload(self.b, [(NC1, "علی", "رضایی", "1", IBAN1, "")])
        names = ["dashboard", "company_list", "company_create", "insurer_list", "insurer_create", "submission_list",
                 "submission_upload", "conflict_list", "employee_list", "message_list", "report", "template_list"]
        for n in names:
            self.assertEqual(self.client.get(reverse(f"insurance:{n}")).status_code, 200, n)
        for url in [reverse("insurance:submission_detail", args=[s2.pk]), reverse("insurance:company_detail", args=[self.a.pk]),
                    reverse("insurance:company_edit", args=[self.a.pk]), reverse("insurance:sample_template"),
                    reverse("insurance:report") + "?export=1&from=1400/01/01", reverse("insurance:message_list") + "?export=1"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)
