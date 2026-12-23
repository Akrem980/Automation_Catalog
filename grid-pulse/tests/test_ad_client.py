
import unittest
from unittest.mock import patch

from checks import ad_client
from models import Status


class ADClientStateTests(unittest.TestCase):

    @patch(
        "checks.ad_client._windows_time_source",
        return_value=("DC01.akrem.local", "DC01.akrem.local"),
    )
    @patch("checks.ad_client.os.name", "nt")
    def test_windows_time_source_matches_dc(self, _source):
        result = ad_client.check_ad_time_synchronization(
            "DC01.akrem.local"
        )
        self.assertEqual(result.status, Status.PASS)

    @patch(
        "checks.ad_client._linux_time_source",
        return_value=(None, "no selected source"),
    )
    @patch("checks.ad_client.os.name", "posix")
    def test_unverifiable_time_source_is_warning(self, _source):
        result = ad_client.check_ad_time_synchronization(
            "DC01.akrem.local"
        )
        self.assertEqual(result.status, Status.WARN)

    @patch("checks.ad_client.os.name", "posix")
    @patch(
        "checks.ad_client._linux_domain_membership",
        return_value=(True, "akrem.local", "realm output"),
    )
    def test_linux_membership_matches_configured_domain(self, _membership):
        result = ad_client.check_ad_domain_membership("akrem.local")
        self.assertEqual(result.status, Status.INFO)
        self.assertIn("joined", result.message)

    @patch("checks.ad_client.os.name", "posix")
    @patch(
        "checks.ad_client._linux_domain_membership",
        return_value=(False, None, "No configured realm"),
    )
    def test_unjoined_linux_client_is_informational(self, _membership):
        result = ad_client.check_ad_domain_membership("akrem.local")
        self.assertEqual(result.status, Status.INFO)
        self.assertIn("could not be confirmed", result.message)

    @patch("checks.ad_client.os.name", "nt")
    @patch(
        "checks.ad_client._windows_domain_membership",
        return_value=(True, "other.local"),
    )
    def test_windows_membership_mismatch_is_informational(self, _membership):
        result = ad_client.check_ad_domain_membership("akrem.local")
        self.assertEqual(result.status, Status.INFO)
        self.assertIn("does not match", result.message)


if __name__ == "__main__":
    unittest.main()
