"""
EMAIL HELPER
--------------
Send account verification and password-reset codes through Gmail SMTP.
"""

import os
import smtplib
import ssl
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.utils import formataddr

EMAIL_ADDRESS = os.getenv("EMAIL_ADDRESS")
EMAIL_APP_PASSWORD = os.getenv("EMAIL_APP_PASSWORD")


def send_otp_email(to_email: str, otp: str, *, signup: bool = False):
    # Gmail app passwords are loaded from environment variables; credentials
    # never belong in source code or the repository.
    if not EMAIL_ADDRESS or not EMAIL_APP_PASSWORD:
        raise RuntimeError("EMAIL_ADDRESS and EMAIL_APP_PASSWORD must be configured")

    msg = MIMEMultipart()
    msg["From"] = formataddr(("FaultQuorum Alerts", EMAIL_ADDRESS))
    msg["To"] = to_email
    purpose = "Signup verification" if signup else "Password reset"
    msg["Subject"] = f"{purpose} code - FaultQuorum"
    action = "verify your email address" if signup else "reset your password"

    body = f"""Hi,

You requested to {action} for FaultQuorum.

Your OTP is: {otp}

This code will expire in 10 minutes. If you did not request this, please ignore this email.

Regards,
FaultQuorum
"""
    msg.attach(MIMEText(body, "plain"))

    with smtplib.SMTP("smtp.gmail.com", 587, timeout=15) as server:
        server.starttls(context=ssl.create_default_context())
        server.login(EMAIL_ADDRESS, EMAIL_APP_PASSWORD)
        server.send_message(msg)

        print("[EMAIL] OTP sent successfully")
