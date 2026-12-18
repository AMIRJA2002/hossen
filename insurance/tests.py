import io
import shutil
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import load_workbook

from .models import (
    ColumnCode, ColumnRule, Company, Conflict, Contact, Employee, Endorsement, EndorsementItem, InsuranceCompany,
    MessageLog, Submission,
)
from .services import coverage, validators as v, workflow

PDF = b"%PDF-1.4\n%test\n"
SAMPLES = Path(__file__).parent / "samples"


def make_national_code(prefix9):
    total = sum(int(prefix9[i]) * (10 - i) for i in range(9)) % 11
    check = total if total < 2 else 11 - total
    return prefix9 + str(check)


def make_iban(bban22):
    check = 98 - int(bban22 + "1827" + "00") % 97
    return f"IR{check:02d}{bban22}"


def fill(kind, rows):
    """فایل نمونه سایت را با سطرهای داده شده پر می‌کند (از ردیف ۳ به بعد)."""
    wb = load_workbook(SAMPLES / f"{kind}.xlsx")
    ws = wb.active
    headers = [c.value for c in ws[1]]
    for i, row in enumerate(rows, start=3):
        for key, value in row.items():
            ws.cell(row=i, column=headers.index(key) + 1, value=value)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


NC_MAIN, NC_DEP, NC_OTHER = (make_national_code(p) for p in ("001234567", "112233445", "223344556"))
IBAN = make_iban("0540102680020817909002")


def main_row(code=NC_MAIN, **kw):
    period = workflow.current_period()
    row = {"Name": "علی", "LName": "رضایی", "CodeKhanvar": code, "CodeMelli": code, "Jens": "26", "BSKind": "31",
           "BeginDate": f"{period}/05", "BsAddKind": "60", "Mobile": "+989121234567", "ShebaAcc": IBAN}
    row.update(kw)
    return row


def dep_row(code=NC_DEP, main=NC_MAIN, **kw):
    row = main_row(code, CodeKhanvar=main, Name="مریم", Jens="27", BSKind="32", Nesbat="12", TakafolKind="21",
                   Mobile="09121234567", ShebaAcc="")
    row.update(kw)
    return row


def dec_row(code=NC_MAIN, main=None, **kw):
    row = {"Name": "علی", "LName": "رضایی", "CodeKhanvar": main or code, "CodeMelli": code, "BSKind": "31",
           "BsAddKind": "ترک کار"}
    if main:
        row.update(BSKind="32", Nesbat="12", TakafolKind="21")
    row.update(kw)
    return row


class ValidatorTests(TestCase):
    def test_basic(self):
        self.assertTrue(v.is_valid_national_code(NC_MAIN))
        self.assertFalse(v.is_valid_national_code("1111111111"))
        self.assertEqual(v.normalize_national_code(float(int(NC_MAIN))), NC_MAIN)
        self.assertTrue(v.is_valid_iban(IBAN))

    def test_mobile_and_dates(self):
        for ok in ("09121234567", "+989121234567", "۰۹۱۲۱۲۳۴۵۶۷"):
            self.assertTrue(v.is_valid_mobile_input(ok), ok)
        for bad in ("9121234567", "+98912123456", "0812345678"):
            self.assertFalse(v.is_valid_mobile_input(bad), bad)
        self.assertEqual(v.parse_jalali_date("1405/9/1"), (1405, 9, 1))
        self.assertEqual(v.parse_jalali_date("14050901"), (1405, 9, 1))
        self.assertIsNone(v.parse_jalali_date("1405/13/01"))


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
        self.user = get_user_model().objects.create_superuser("admin", password="pass12345")
        self.client.force_login(self.user)
        self.c1 = Company.objects.create(name="شرکت الف", code="A")
        self.c2 = Company.objects.create(name="شرکت ب", code="B")
        Contact.objects.create(company=self.c1, title="رابط الف", eitaa_id="a_ch")
        Contact.objects.create(company=self.c2, title="رابط ب", eitaa_id="b_ch")
        self.ins = InsuranceCompany.objects.create(name="بیمه", code="INS", is_default=True)
        Contact.objects.create(insurer=self.ins, title="صدور", eitaa_id="ins_ch")

    def upload(self, company, kind, rows):
        resp = self.client.post(reverse("insurance:submission_upload"), {
            "company": company.pk, "kind": kind,
            "excel_file": SimpleUploadedFile("list.xlsx", fill(kind, rows)),
            "letter_file": SimpleUploadedFile("letter.pdf", PDF, content_type="application/pdf"),
        })
        return resp, Submission.objects.order_by("-pk").first()

    def errors_of(self, sub):
        return " | ".join(e for r in sub.rows.all() for e in r.errors)

    # -----------------------------------------------------------------
    def test_sample_file_is_served_unchanged(self):
        resp = self.client.get(reverse("insurance:sample_template", args=["increase"]))
        self.assertEqual(b"".join(resp.streaming_content), (SAMPLES / "increase.xlsx").read_bytes())

    def test_valid_increase_does_not_insure_anyone(self):
        _, sub = self.upload(self.c1, "increase", [main_row(), dep_row()])
        self.assertEqual(sub.status, Submission.Status.VALID, self.errors_of(sub))
        self.assertEqual(sub.valid_rows, 2)
        self.assertEqual(sub.period, workflow.current_period())
        self.assertFalse(Employee.objects.exists())
        self.assertTrue(MessageLog.objects.filter(template_key="received").exists())
        row = sub.rows.get(national_code=NC_MAIN)
        self.assertEqual(row.mobile, "09121234567")  # فقط در دیتابیس نرمال شده

    def test_column_rules(self):
        period = workflow.current_period()
        cases = [
            (main_row(PersonelCode="123"), "PersonelCode"),
            (main_row(BeginDate=f"{period}/26"), "روز باید بین ۱ تا 25"),
            (main_row(BeginDate="1390/01/05"), "همان ماه"),
            (main_row(Jens="28"), "Jens"),
            (main_row(BsAddKind="49"), "فعلاً قابل استفاده نیست"),
            (main_row(Mobile="9121234567"), "موبایل"),
            (main_row(Nesbat="12"), "Nesbat"),
            (dep_row(TakafolKind=""), "TakafolKind باید ۲۱"),
            (main_row(CodeMelli="1234567890"), "کد ملی"),
        ]
        for row, expected in cases:
            with self.subTest(expected=expected):
                Submission.objects.all().delete()
                _, sub = self.upload(self.c1, "increase", [row])
                self.assertEqual(sub.status, Submission.Status.INVALID)
                self.assertIn(expected, self.errors_of(sub))
        msg = MessageLog.objects.filter(template_key="invalid").first()
        self.assertIn("سطر 3", msg.text)

    def test_rules_are_editable(self):
        _, sub = self.upload(self.c1, "increase", [main_row(PersonelCode="123")])
        self.assertEqual(sub.status, Submission.Status.INVALID)
        ColumnRule.objects.filter(kind="increase", column="PersonelCode").update(requirement="optional")
        ColumnCode.objects.filter(column="BsAddKind", value="49").update(is_active=True)
        workflow.validate_submission(sub)
        self.assertEqual(sub.status, Submission.Status.VALID, self.errors_of(sub))

    def test_monthly_limit(self):
        _, first = self.upload(self.c1, "increase", [main_row()])
        resp, latest = self.upload(self.c1, "decrease", [dec_row()])
        self.assertEqual(latest, first)  # دومی ساخته نشد
        self.assertContains(resp, "فقط یک‌بار")
        workflow.cancel_submission(first)
        _, again = self.upload(self.c1, "increase", [main_row()])
        self.assertNotEqual(again, first)
        # شرکت دیگر محدودیتی ندارد
        _, other = self.upload(self.c2, "increase", [main_row(NC_OTHER)])
        self.assertEqual(other.company, self.c2)

    def test_endorsement_flow(self):
        _, sub = self.upload(self.c1, "increase", [main_row(), dep_row()])
        workflow.send_to_insurer(sub, self.ins, self.user)
        self.assertEqual(sub.status, Submission.Status.SENT)
        sent = MessageLog.objects.get(template_key="to_insurer")
        self.assertTrue(sent.attachment_name.endswith(".xlsx"))
        self.assertFalse(Employee.objects.exists())

        endo_file = SimpleUploadedFile("endo.xlsx", fill("increase", [main_row(), main_row(NC_OTHER)]))
        resp = self.client.post(reverse("insurance:coverage_home"), {
            "form": "endorsement", "insurer": self.ins.pk, "number": "77", "file": endo_file,
            "submissions": [sub.pk],
        })
        endo = Endorsement.objects.get()
        self.assertRedirects(resp, reverse("insurance:endorsement_detail", args=[endo.pk]))
        self.assertEqual((endo.matched, endo.not_insured, endo.extra), (1, 1, 1))
        self.assertFalse(Employee.objects.exists())  # هنوز پیش‌نمایش است

        self.client.post(reverse("insurance:endorsement_action", args=[endo.pk, "apply"]))
        endo.refresh_from_db()
        sub.refresh_from_db()
        self.assertEqual(endo.status, Endorsement.Status.APPLIED)
        self.assertEqual(sub.status, Submission.Status.APPLIED)
        emp = Employee.objects.get()
        self.assertEqual((emp.national_code, emp.status, emp.company), (NC_MAIN, Employee.Status.ACTIVE, self.c1))
        resp = self.client.get(reverse("insurance:not_insured_list"))
        self.assertContains(resp, NC_DEP)
        self.assertEqual(EndorsementItem.objects.filter(result="not_insured").count(), 1)

    def test_decrease_with_dependent_needs_confirmation_and_ends_household(self):
        _, inc = self.upload(self.c1, "increase", [main_row(), dep_row()])
        coverage.apply_increase_list(inc, self.user)
        self.assertEqual(Employee.objects.filter(status="active").count(), 2)
        Submission.objects.filter(pk=inc.pk).update(period="1300/01")  # سهمیه این ماه آزاد شود

        resp, dec = self.upload(self.c1, "decrease", [dec_row(NC_DEP, main=NC_MAIN)])
        self.assertEqual(dec.status, Submission.Status.PENDING, self.errors_of(dec))
        page = self.client.get(reverse("insurance:submission_detail", args=[dec.pk]))
        self.assertContains(page, "مورد فرعی یافت شد")
        self.client.post(reverse("insurance:submission_action", args=[dec.pk, "confirm_dependents"]))
        dec.refresh_from_db()
        self.assertEqual(dec.status, Submission.Status.VALID)

        self.client.post(reverse("insurance:apply_list", args=[dec.pk]))
        ended = Employee.objects.filter(status=Employee.Status.ENDED)
        self.assertEqual(set(ended.values_list("national_code", flat=True)), {NC_MAIN, NC_DEP})
        self.assertEqual(ended.get(national_code=NC_MAIN).end_reason, "ترک کار")
        self.assertContains(self.client.get(reverse("insurance:ended_list")), NC_MAIN)

    def test_used_insurance_rejects_decrease(self):
        _, inc = self.upload(self.c1, "increase", [main_row(), dep_row()])
        coverage.apply_increase_list(inc, self.user)
        Submission.objects.filter(pk=inc.pk).update(period="1300/01")
        dep = Employee.objects.get(national_code=NC_DEP)
        self.client.post(reverse("insurance:employee_used", args=[dep.pk]), {"used": "1"})
        dep.refresh_from_db()
        self.assertTrue(dep.used_insurance)

        _, dec = self.upload(self.c1, "decrease", [dec_row(NC_MAIN)])
        self.assertEqual(dec.status, Submission.Status.INVALID)
        self.assertIn("از بیمه خود استفاده کرده", self.errors_of(dec))
        msg = MessageLog.objects.filter(template_key="invalid").latest("created_at")
        self.assertIn("تا زمان تسویه حساب", msg.text)

    def test_cross_company_conflict(self):
        _, inc = self.upload(self.c1, "increase", [main_row()])
        coverage.apply_increase_list(inc, self.user)
        _, other = self.upload(self.c2, "increase", [main_row()])
        self.assertEqual(other.status, Submission.Status.CONFLICT)
        conflict = Conflict.objects.get()
        workflow.resolve_conflict(conflict, "reject", self.user)
        other.refresh_from_db()
        self.assertEqual(other.excluded_rows, 1)

    def test_manual_add(self):
        resp = self.client.post(reverse("insurance:coverage_home"), {
            "form": "manual", "m-company": self.c1.pk, "m-national_code": NC_OTHER, "m-first_name": "سارا",
            "m-last_name": "احمدی", "m-bs_kind": "31", "m-relation": "", "m-gender": "27",
            "m-mobile": "+989121234567",
        })
        emp = Employee.objects.get(national_code=NC_OTHER)
        self.assertRedirects(resp, reverse("insurance:employee_detail", args=[emp.pk]))
        self.assertEqual((emp.source, emp.mobile, emp.household_code), ("manual", "09121234567", NC_OTHER))

    def test_pages_render(self):
        _, sub = self.upload(self.c1, "increase", [main_row(), dep_row()])
        coverage.apply_increase_list(sub, self.user)
        emp = Employee.objects.first()
        for name, args in [
            ("dashboard", []), ("company_list", []), ("insurer_list", []), ("submission_list", []),
            ("submission_upload", []), ("submission_detail", [sub.pk]), ("conflict_list", []),
            ("employee_list", []), ("employee_detail", [emp.pk]), ("message_list", []), ("report", []),
            ("template_list", []), ("coverage_home", []), ("ended_list", []), ("not_insured_list", []),
            ("excel_settings", []), ("apply_list", [sub.pk]),
        ]:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(f"insurance:{name}", args=args)).status_code, 200)
