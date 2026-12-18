"""Live checks that US NOAA Atlas 14 retrieval keeps TLS verification enabled."""

from __future__ import annotations

import ssl
import unittest
from providers.idf_us import (
    NOAA_TLS_INTERMEDIATE_CERT,
    _fetch_noaa_pfds_point,
    _noaa_ssl_context,
    get_us_idf_curves,
)


WACO_KY_QUERY = "Waco, KY"


class NoaaTlsVerificationTests(unittest.TestCase):
    def test_bundled_intermediate_is_present(self):
        self.assertTrue(NOAA_TLS_INTERMEDIATE_CERT.is_file(), NOAA_TLS_INTERMEDIATE_CERT)

    def test_ssl_context_keeps_certificate_and_hostname_checks(self):
        context = _noaa_ssl_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_noaa_fetch_succeeds_for_waco_ky_with_verification_on(self):
        noaa_data = _fetch_noaa_pfds_point(
            37.7425804,
            -84.1440947,
            data_type="intensity",
            series="ams",
        )
        self.assertTrue(noaa_data["quantiles"])
        self.assertGreater(len(noaa_data["quantiles"]), 0)

    def test_us_idf_lookup_loads_waco_ky(self):
        payload, status_code = get_us_idf_curves(location_query=WACO_KY_QUERY)
        self.assertEqual(status_code, 200)
        self.assertEqual(payload.get("code"), "us_provider_live_preview")
        self.assertEqual(payload.get("provider", {}).get("status"), "live_preview")
        self.assertTrue(payload.get("data"))
        location = payload.get("location") or {}
        self.assertIn("Kentucky", str(location.get("state") or location.get("label") or ""))
        first_row = payload["data"][0]
        self.assertIn("duration", first_row)
        self.assertTrue(any(key.isdigit() for key in first_row))


if __name__ == "__main__":
    unittest.main()
