"""Check NOAA Atlas 14 TLS and fail when the US IDF lookup would break."""

from __future__ import annotations

import json
import os
import smtplib
import socket
import ssl
import subprocess
import sys
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any, Dict, Optional, Tuple

from providers.idf_us import (
    NOAA_TLS_INTERMEDIATE_CERT,
    _fetch_noaa_pfds_point,
    _noaa_ssl_context,
)


NOAA_HOST = "hdsc.nws.noaa.gov"
NOAA_PORT = 443
WACO_KY_LAT = 37.7425804
WACO_KY_LON = -84.1440947
EXPECTED_INTERMEDIATE_CN = "DigiCert Global G2 TLS RSA SHA256 2020 CA1"
EXPIRY_WARNING_DAYS = 21
ALERT_EMAIL_DEFAULT = "fernando.davila@civispec.com"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_cert_time(value: str) -> datetime:
    return datetime.strptime(value, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)


def _common_name(name_tuples: Any) -> Optional[str]:
    if not name_tuples:
        return None
    for group in name_tuples:
        for key, value in group:
            if key == "commonName":
                return value
    return None


def _days_until(expires_at: datetime) -> int:
    return int((expires_at - _utc_now()).total_seconds() // 86400)


def _handshake(context: ssl.SSLContext) -> Dict[str, Any]:
    with socket.create_connection((NOAA_HOST, NOAA_PORT), timeout=15) as sock:
        with context.wrap_socket(sock, server_hostname=NOAA_HOST) as ssock:
            cert = ssock.getpeercert()
            cipher = ssock.cipher()
    expires_at = _parse_cert_time(cert["notAfter"])
    return {
        "subject": _common_name(cert.get("subject")),
        "issuer": _common_name(cert.get("issuer")),
        "not_after": expires_at.isoformat(),
        "days_remaining": _days_until(expires_at),
        "cipher": cipher[0] if cipher else None,
        "tls_version": cipher[1] if cipher else None,
    }


def _probe_default_tls() -> Dict[str, Any]:
    context = ssl.create_default_context()
    try:
        details = _handshake(context)
        return {"ok": True, "error": None, "certificate": details}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "certificate": None}


def _probe_app_tls() -> Dict[str, Any]:
    context = _noaa_ssl_context()
    if context.verify_mode != ssl.CERT_REQUIRED or not context.check_hostname:
        return {
            "ok": False,
            "error": "NOAA SSL context is not enforcing certificate and hostname checks.",
            "certificate": None,
        }
    try:
        details = _handshake(context)
        return {"ok": True, "error": None, "certificate": details}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "certificate": None}


def _probe_waco_fetch() -> Dict[str, Any]:
    try:
        noaa_data = _fetch_noaa_pfds_point(
            WACO_KY_LAT,
            WACO_KY_LON,
            data_type="intensity",
            series="ams",
        )
        rows = noaa_data.get("quantiles") or []
        if not rows:
            return {"ok": False, "error": "NOAA returned no Atlas 14 values for Waco, KY."}
        return {
            "ok": True,
            "error": None,
            "region": noaa_data.get("region"),
            "row_count": len(rows),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _intermediate_status() -> Dict[str, Any]:
    if not NOAA_TLS_INTERMEDIATE_CERT.is_file():
        return {
            "ok": False,
            "error": f"Missing bundled intermediate: {NOAA_TLS_INTERMEDIATE_CERT}",
        }
    decoded = subprocess.check_output(
        [
            "openssl",
            "x509",
            "-in",
            str(NOAA_TLS_INTERMEDIATE_CERT),
            "-noout",
            "-subject",
            "-issuer",
            "-enddate",
        ],
        text=True,
    )
    fields = {}
    for line in decoded.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        fields[key.strip()] = value.strip()
    expires_at = _parse_cert_time(fields["notAfter"])
    subject = fields.get("subject", "").split("CN = ")[-1] or None
    issuer = fields.get("issuer", "").split("CN = ")[-1] or None
    days_remaining = _days_until(expires_at)
    ok = subject == EXPECTED_INTERMEDIATE_CN and days_remaining > 0
    return {
        "ok": ok,
        "subject": subject,
        "issuer": issuer,
        "not_after": expires_at.isoformat(),
        "days_remaining": days_remaining,
        "error": None if ok else "Bundled DigiCert intermediate is missing, renamed, or expired.",
    }


def collect_report() -> Dict[str, Any]:
    default_tls = _probe_default_tls()
    app_tls = _probe_app_tls()
    waco_fetch = _probe_waco_fetch()
    intermediate = _intermediate_status()

    leaf = (app_tls.get("certificate") or {}) if app_tls.get("ok") else {}
    issuer = leaf.get("issuer")
    days_remaining = leaf.get("days_remaining")

    problems = []
    notes = []

    if not intermediate.get("ok"):
        problems.append(intermediate.get("error") or "Bundled intermediate check failed.")
    elif intermediate.get("days_remaining", 0) <= EXPIRY_WARNING_DAYS:
        problems.append(
            "Bundled DigiCert intermediate expires in "
            f"{intermediate.get('days_remaining')} days."
        )

    if not app_tls.get("ok"):
        problems.append(f"App TLS verification failed: {app_tls.get('error')}")
    elif issuer and issuer != EXPECTED_INTERMEDIATE_CN:
        problems.append(
            "NOAA leaf certificate issuer changed to "
            f"{issuer}. Update the bundled intermediate."
        )
    elif isinstance(days_remaining, int) and days_remaining <= EXPIRY_WARNING_DAYS:
        problems.append(f"NOAA leaf certificate expires in {days_remaining} days.")

    if not waco_fetch.get("ok"):
        problems.append(f"Waco, KY Atlas 14 fetch failed: {waco_fetch.get('error')}")

    if default_tls.get("ok"):
        notes.append("Default certificate checking now succeeds. NOAA is sending a complete chain.")
    else:
        notes.append(
            "Default certificate checking still fails, which matches NOAA omitting the intermediate. "
            "The app workaround is what keeps US lookups working."
        )

    status = "alert" if problems else "ok"
    return {
        "status": status,
        "checked_at": _utc_now().isoformat(),
        "host": NOAA_HOST,
        "default_tls": default_tls,
        "app_tls": app_tls,
        "waco_ky_fetch": waco_fetch,
        "bundled_intermediate": intermediate,
        "problems": problems,
        "notes": notes,
    }


def _alert_body(report: Dict[str, Any]) -> str:
    lines = [
        "CiviSpec NOAA TLS monitor found a problem that can break US Atlas 14 lookups.",
        "",
        f"Checked at: {report.get('checked_at')}",
        f"Host: {report.get('host')}",
        "",
        "Problems:",
    ]
    for problem in report.get("problems") or []:
        lines.append(f"- {problem}")
    lines.extend(["", "Notes:"])
    for note in report.get("notes") or []:
        lines.append(f"- {note}")
    lines.extend(["", "Full report:", json.dumps(report, indent=2)])
    return "\n".join(lines)


def send_alert_email(report: Dict[str, Any]) -> Tuple[bool, str]:
    email_user = (os.environ.get("EMAIL_USER") or "").strip()
    email_pass = (os.environ.get("EMAIL_PASS") or "").strip().replace(" ", "")
    to_email = (os.environ.get("CONTACT_TO_EMAIL") or ALERT_EMAIL_DEFAULT).strip()
    if not email_user or not email_pass:
        return False, "email_not_configured"

    msg = EmailMessage()
    msg["Subject"] = "CiviSpec alert: NOAA Atlas 14 TLS check failed"
    msg["From"] = email_user
    msg["To"] = to_email
    msg.set_content(_alert_body(report))
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
            smtp.login(email_user, email_pass)
            smtp.send_message(msg)
    except Exception as exc:
        return False, str(exc)
    return True, "sent"


def main(argv: Optional[list] = None) -> int:
    del argv
    report = collect_report()
    print(json.dumps(report, indent=2))
    if report["status"] == "ok":
        return 0

    emailed, email_status = send_alert_email(report)
    if emailed:
        print("Alert email sent.", file=sys.stderr)
    else:
        print(f"Alert email not sent: {email_status}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
