"""Checks for the NOAA TLS monitor."""

from __future__ import annotations

import ssl
import unittest

from monitor_noaa_tls import collect_report
from providers.idf_us import _noaa_ssl_context


class NoaaTlsMonitorTests(unittest.TestCase):
    def test_app_ssl_context_keeps_verification_on(self):
        context = _noaa_ssl_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_live_monitor_passes_for_current_noaa_workaround(self):
        report = collect_report()
        self.assertEqual(report["status"], "ok", report)
        self.assertTrue(report["app_tls"]["ok"], report["app_tls"])
        self.assertTrue(report["waco_ky_fetch"]["ok"], report["waco_ky_fetch"])
        self.assertEqual(
            report["app_tls"]["certificate"]["issuer"],
            "DigiCert Global G2 TLS RSA SHA256 2020 CA1",
        )
        self.assertTrue(report["bundled_intermediate"]["ok"], report["bundled_intermediate"])


if __name__ == "__main__":
    unittest.main()
