"""
ارسال پیام به ایتا از طریق API ایتایار (https://eitaayar.ir).

    POST {BASE_URL}/{TOKEN}/sendMessage   chat_id, text
    POST {BASE_URL}/{TOKEN}/sendFile      chat_id, caption, file

هر ارسال (موفق، ناموفق یا شبیه‌سازی) در MessageLog ثبت می‌شود.
اگر EITAA_TOKEN خالی باشد هیچ درخواستی بیرون نمی‌رود و وضعیت «شبیه‌سازی» ثبت می‌شود.
"""

import logging

import requests
from django.conf import settings

from ..models import AuditEvent, MessageLog
from .audit import log_event

logger = logging.getLogger(__name__)

# محدودیت طول کپشن فایل؛ متن بلندتر جداگانه ارسال می‌شود
CAPTION_LIMIT = 1000


class EitaaClient:
    def __init__(self):
        conf = settings.EITAA
        self.token = conf["TOKEN"]
        self.base = conf["BASE_URL"].rstrip("/")
        self.timeout = conf["TIMEOUT"]

    @property
    def enabled(self):
        return bool(self.token)

    def _post(self, method, data, files=None):
        url = f"{self.base}/{self.token}/{method}"
        resp = requests.post(url, data=data, files=files, timeout=self.timeout)
        body = resp.text[:2000]
        ok = resp.ok
        try:
            ok = ok and resp.json().get("ok", True)
        except ValueError:
            pass
        return ok, body

    def get_me(self):
        """بررسی اتصال و درستی توکن. خروجی: (ok, متن پاسخ)"""
        if not self.enabled:
            return False, "EITAA_TOKEN تنظیم نشده است."
        try:
            resp = requests.get(f"{self.base}/{self.token}/getMe", timeout=self.timeout)
            ok = resp.ok
            try:
                ok = ok and bool(resp.json().get("ok", True))
            except ValueError:
                ok = False
            return ok, resp.text[:1000]
        except requests.RequestException as exc:
            return False, str(exc)

    def send(self, chat_id, text, file_name=None, file_bytes=None):
        """خروجی: (status, response_text)"""
        if not self.enabled:
            return MessageLog.Status.SIMULATED, "EITAA_TOKEN تنظیم نشده؛ پیام فقط ثبت شد."
        try:
            if file_bytes:
                caption = text if len(text) <= CAPTION_LIMIT else ""
                ok, body = self._post(
                    "sendFile", {"chat_id": chat_id, "caption": caption},
                    files={"file": (file_name, file_bytes)},
                )
                if ok and not caption:
                    ok, body2 = self._post("sendMessage", {"chat_id": chat_id, "text": text})
                    body = f"{body}\n{body2}"
            else:
                ok, body = self._post("sendMessage", {"chat_id": chat_id, "text": text})
            return (MessageLog.Status.SENT if ok else MessageLog.Status.FAILED), body
        except requests.RequestException as exc:
            logger.exception("Eitaa send failed")
            return MessageLog.Status.FAILED, str(exc)


def notify(contacts, text, *, template_key="", company=None, insurer=None, submission=None,
           user=None, file_name=None, file_bytes=None):
    """ارسال یک متن به لیستی از Contact و ثبت لاگ برای هرکدام."""
    client = EitaaClient()
    logs = []
    for contact in contacts:
        status, response = client.send(contact.eitaa_id, text, file_name, file_bytes)
        logs.append(MessageLog.objects.create(
            template_key=template_key, contact=contact,
            recipient_title=contact.title, recipient_id=contact.eitaa_id, recipient_phone=contact.phone,
            company=company, insurer=insurer, submission=submission,
            text=text, attachment_name=file_name or "", status=status, response=response, sent_by=user,
        ))
        log_event(
            AuditEvent.Action.MESSAGE_SENT,
            f"پیام «{MessageLog(template_key=template_key).get_template_key_display()}» به {contact.title} "
            f"({contact.eitaa_id}) — {MessageLog(status=status).get_status_display()}",
            user=user, company=company, insurer=insurer, submission=submission,
            meta={"contact_id": contact.pk, "status": status},
        )
    return logs
