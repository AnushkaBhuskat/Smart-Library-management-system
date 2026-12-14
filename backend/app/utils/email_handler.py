import os
import json
import uuid
import logging
import smtplib
import urllib.request
import urllib.error
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import make_msgid, formatdate

SMTP_HOST = os.getenv("SMTP_HOST") or "smtp.gmail.com"
SMTP_PORT = int(os.getenv("SMTP_PORT") or "587")
SMTP_USER = os.getenv("SMTP_USER") or os.getenv("MAIL_FROM")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD") or os.getenv("MAIL_PASSWORD")
_EXPLICIT_MAIL_FROM = os.getenv("MAIL_FROM") or SMTP_USER
MAIL_FROM = _EXPLICIT_MAIL_FROM or "noreply@cetguru.com"
MAIL_FROM_NAME = os.getenv("MAIL_FROM_NAME") or "Smart Library"
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "").strip()
BREVO_API_KEY = os.getenv("BREVO_API_KEY", "").strip()

_LAST_EMAIL_ERROR: str | None = None


def get_last_email_error() -> str | None:
    return _LAST_EMAIL_ERROR


def is_valid_config_val(val: str | None) -> bool:
    if not val:
        return False
    val_str = str(val).strip().lower()
    return val_str not in ["none", "null", "todo", "change_me", "", "your_email@gmail.com", "your_library_email@gmail.com", "your_gmail_app_password"]


SMTP_CONFIGURED = is_valid_config_val(SMTP_USER) and is_valid_config_val(SMTP_PASSWORD)
HTTPS_CONFIGURED = is_valid_config_val(RESEND_API_KEY) or is_valid_config_val(BREVO_API_KEY)
EMAIL_CONFIGURED = HTTPS_CONFIGURED or SMTP_CONFIGURED

if not EMAIL_CONFIGURED:
    logging.warning(
        "[email_handler] Email provider not configured (set RESEND_API_KEY / BREVO_API_KEY for Render HTTPS, "
        "or SMTP_USER / SMTP_PASSWORD for SMTP)."
    )


def _send_via_resend(recipient_email: str, subject: str, html_content: str, plain_content: str) -> bool:
    global _LAST_EMAIL_ERROR
    sender_email = _EXPLICIT_MAIL_FROM if is_valid_config_val(_EXPLICIT_MAIL_FROM) else "onboarding@resend.dev"
    from_addr = f"{MAIL_FROM_NAME} <{sender_email}>"
    payload = {
        "from": from_addr,
        "to": [recipient_email],
        "subject": subject,
        "html": html_content,
    }
    if plain_content:
        payload["text"] = plain_content

    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {RESEND_API_KEY}",
            "Content-Type": "application/json",
            "User-Agent": "SmartLibrary/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if 200 <= resp.status < 300:
                _LAST_EMAIL_ERROR = None
                logging.info(f"[email_handler] Email sent via Resend to {recipient_email}: {subject}")
                return True
            _LAST_EMAIL_ERROR = f"Resend API returned HTTP {resp.status}"
            return False
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        _LAST_EMAIL_ERROR = f"Resend HTTP {e.code}: {err_body}"
        logging.error(f"[email_handler] {_LAST_EMAIL_ERROR}")
        return False
    except Exception as e:
        _LAST_EMAIL_ERROR = f"Resend request failed: {e}"
        logging.error(f"[email_handler] {_LAST_EMAIL_ERROR}")
        return False


def _send_via_brevo(recipient_email: str, subject: str, html_content: str, plain_content: str) -> bool:
    global _LAST_EMAIL_ERROR
    payload = {
        "sender": {"name": MAIL_FROM_NAME, "email": MAIL_FROM},
        "to": [{"email": recipient_email}],
        "subject": subject,
        "htmlContent": html_content,
    }
    if plain_content:
        payload["textContent"] = plain_content

    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "api-key": BREVO_API_KEY,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if 200 <= resp.status < 300:
                _LAST_EMAIL_ERROR = None
                logging.info(f"[email_handler] Email sent via Brevo to {recipient_email}: {subject}")
                return True
            _LAST_EMAIL_ERROR = f"Brevo API returned HTTP {resp.status}"
            return False
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        _LAST_EMAIL_ERROR = f"Brevo HTTP {e.code}: {err_body}"
        logging.error(f"[email_handler] {_LAST_EMAIL_ERROR}")
        return False
    except Exception as e:
        _LAST_EMAIL_ERROR = f"Brevo request failed: {e}"
        logging.error(f"[email_handler] {_LAST_EMAIL_ERROR}")
        return False


def send_html_email(recipient_email: str, subject: str, html_content: str, plain_content: str = "") -> bool:
    """
    Sends a rich multipart HTML email.
    Prefers HTTPS email APIs (Resend/Brevo) when configured (required on Render free tier where SMTP ports are blocked),
    and falls back to configured SMTP (STARTTLS 587 or SSL 465).
    """
    global _LAST_EMAIL_ERROR

    if not recipient_email or not recipient_email.strip():
        _LAST_EMAIL_ERROR = "No recipient email specified."
        logging.warning("[email_handler] No recipient email specified.")
        return False

    recipient_email = recipient_email.strip()

    if not EMAIL_CONFIGURED:
        _LAST_EMAIL_ERROR = (
            "Email service is not configured on the backend. "
            "Set RESEND_API_KEY or BREVO_API_KEY (recommended on Render free tier), "
            "or SMTP_USER and SMTP_PASSWORD in Render Environment Variables."
        )
        logging.warning(f"[email_handler] {_LAST_EMAIL_ERROR} (To: {recipient_email}, Subject: {subject})")
        return False

    # Prefer HTTPS providers (port 443 is never blocked on Render free tier)
    if is_valid_config_val(RESEND_API_KEY):
        if _send_via_resend(recipient_email, subject, html_content, plain_content):
            return True
        if not is_valid_config_val(BREVO_API_KEY) and not SMTP_CONFIGURED:
            return False

    if is_valid_config_val(BREVO_API_KEY):
        if _send_via_brevo(recipient_email, subject, html_content, plain_content):
            return True
        if not SMTP_CONFIGURED:
            return False

    try:
        msg = MIMEMultipart("alternative")
        msg["From"] = f"{MAIL_FROM_NAME} <{MAIL_FROM}>"
        msg["To"] = recipient_email
        msg["Subject"] = subject
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain="smartlibrary.edu")
        msg["X-Entity-Ref-ID"] = str(uuid.uuid4())

        if plain_content:
            msg.attach(MIMEText(plain_content, "plain", "utf-8"))
        msg.attach(MIMEText(html_content, "html", "utf-8"))

        if SMTP_PORT == 465:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=12) as server:
                server.ehlo()
                server.login(SMTP_USER, SMTP_PASSWORD)
                server.sendmail(MAIL_FROM, [recipient_email], msg.as_string())
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=12) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(SMTP_USER, SMTP_PASSWORD)
                server.sendmail(MAIL_FROM, [recipient_email], msg.as_string())

        _LAST_EMAIL_ERROR = None
        logging.info(f"[email_handler] Email successfully sent to {recipient_email}: {subject}")
        return True
    except Exception as e:
        _LAST_EMAIL_ERROR = (
            f"SMTP connection/auth failed ({SMTP_HOST}:{SMTP_PORT}): {str(e)}. "
            "Note: Render free-tier web services block outbound SMTP ports (25/465/587); use RESEND_API_KEY or BREVO_API_KEY."
        )
        logging.error(f"[email_handler] Gmail SMTP failed for {recipient_email}: {str(e)}")
        return False


def send_otp_email(recipient_email: str, otp_code: str):
    subject = "Smart Library - Password Reset OTP Code"
    plain_text = f"""Hello,

Your Smart Library password reset verification code is: {otp_code}

This code is valid for 15 minutes. If you did not request a password reset, please ignore this email.

Regards,
{MAIL_FROM_NAME} Team
"""
    html_text = f"""
    <div style="font-family: Arial, sans-serif; max-width: 500px; margin: 0 auto; padding: 20px; border: 1px solid #E2E8F0; border-radius: 12px; background: #ffffff;">
        <h2 style="color: #1E3A8A; margin-bottom: 8px;">Smart Library System</h2>
        <p style="color: #475569; font-size: 14px;">Password Reset Verification Code</p>
        <div style="margin: 24px 0; padding: 16px; background: #EFF6FF; border-left: 4px solid #2563EB; border-radius: 8px; text-align: center;">
            <span style="font-size: 32px; font-weight: bold; letter-spacing: 6px; color: #1D4ED8;">{otp_code}</span>
        </div>
        <p style="color: #64748B; font-size: 13px;">This code is valid for 15 minutes. If you did not request this, please ignore this email.</p>
        <hr style="border: none; border-top: 1px solid #F1F5F9; margin: 20px 0;" />
        <p style="color: #94A3B8; font-size: 11px; text-align: center;">&copy; Smart Library Management System</p>
    </div>
    """
    return send_html_email(recipient_email, subject, html_text, plain_text)
