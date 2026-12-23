import socket
import unittest
from unittest.mock import MagicMock, patch

from checks import ad
from models import Status


def _name(name: str) -> bytes:
    result = bytearray()
    for label in name.rstrip(".").split("."):
        encoded = label.encode("ascii")
        result.append(len(encoded))
        result.extend(encoded)
    result.append(0)
    return bytes(result)


def _srv_packet(
    records,
    transaction_id=0x1234,
    rcode=0,
    tc=False,
    echoed_name=None,
    echoed_type=ad.SRV_QUERY_TYPE,
    echoed_class=1,
):
    packet = bytearray()
    packet.extend(transaction_id.to_bytes(2, "big"))
    flags = 0x8180 | rcode
    if tc:
        flags |= 0x0200
    packet.extend(flags.to_bytes(2, "big"))
    packet.extend(b"\x00\x01")
    packet.extend(len(records).to_bytes(2, "big"))
    packet.extend(b"\x00\x00\x00\x00")
    packet.extend(_name(echoed_name or "_ldap._tcp.dc._msdcs.akrem.local"))
    packet.extend(
        echoed_type.to_bytes(2, "big")
        + echoed_class.to_bytes(2, "big")
    )

    for priority, weight, port, target in records:
        packet.extend(b"\xc0\x0c")
        packet.extend(b"\x00\x21\x00\x01")
        packet.extend(b"\x00\x00\x00\x3c")
        target_bytes = _name(target)
        packet.extend((6 + len(target_bytes)).to_bytes(2, "big"))
        packet.extend(priority.to_bytes(2, "big"))
        packet.extend(weight.to_bytes(2, "big"))
        packet.extend(port.to_bytes(2, "big"))
        packet.extend(target_bytes)
    return bytes(packet)


class ActiveDirectoryTests(unittest.TestCase):
    @patch("checks.ad.load_domain", return_value="akrem.local")
    @patch("checks.ad._resolve_ipv4_with_dns", return_value=(["192.168.56.10"], []))
    def test_successful_domain_resolution(self, resolve_dns, load_domain):
        result = ad.check_ad_domain_resolution()
        self.assertEqual(result.status, Status.PASS)

    @patch("checks.ad.load_domain", return_value="akrem.local")
    @patch(
        "checks.ad._resolve_ipv4_with_dns",
        return_value=([], ["192.168.56.1: DNS query timed out"]),
    )
    def test_failed_domain_resolution(self, resolve_dns, load_domain):
        result = ad.check_ad_domain_resolution()
        self.assertEqual(result.status, Status.FAIL)
        self.assertIn("timed out", result.message)
        self.assertIn("AD-aware DNS", result.hint)

    @patch("checks.ad._get_dns_servers", return_value=["192.168.56.1"])
    @patch("checks.ad.load_domain", return_value="akrem.local")
    @patch("checks.ad._query_dns_srv")
    def test_valid_srv_discovery(self, query, load_domain, get_servers):
        query.return_value = [ad.SRVRecord(0, 100, 389, "DC01.akrem.local")]
        result = ad.check_ad_dc_discovery()
        self.assertEqual(result.status, Status.PASS)
        self.assertEqual(ad._selected_dc_hostname, "DC01.akrem.local")

    @patch("checks.ad._get_dns_servers", return_value=["192.168.56.1"])
    @patch("checks.ad.load_domain", return_value="akrem.local")
    @patch("checks.ad._query_dns_srv", return_value=[])
    def test_empty_srv_response(self, query, load_domain, get_servers):
        result = ad.check_ad_dc_discovery()
        self.assertEqual(result.status, Status.FAIL)

    @patch("checks.ad._get_dns_servers", return_value=["192.168.56.1"])
    @patch("checks.ad.load_domain", return_value="akrem.local")
    @patch("checks.ad._query_dns_srv", side_effect=socket.timeout("timed out"))
    def test_dns_timeout(self, query, load_domain, get_servers):
        result = ad.check_ad_dc_discovery()
        self.assertEqual(result.status, Status.FAIL)
        self.assertIn("timed out", result.message)

    def test_malformed_dns_response(self):
        with self.assertRaises(ad.DNSResponseError):
            ad._parse_srv_response(b"\x12")

    def test_compression_pointer_parsing(self):
        packet = _srv_packet([(0, 100, 389, "DC01.akrem.local")])
        records = ad._parse_srv_response(
            packet,
            0x1234,
            "_ldap._tcp.dc._msdcs.akrem.local",
        )
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].target, "DC01.akrem.local")

    def test_compression_pointer_loop(self):
        packet = bytearray(
            _srv_packet([(0, 100, 389, "DC01.akrem.local")])
        )
        packet.extend(b"\x00")
        loop_packet = packet[:12]
        loop_packet.extend(b"\xc0\x0c")
        loop_packet.extend(b"\x00\x00")
        with self.assertRaises(ad.DNSResponseError):
            ad._decode_dns_name(bytes(loop_packet), 12)

    def test_transaction_id_mismatch(self):
        packet = _srv_packet([(0, 100, 389, "DC01.akrem.local")])
        with self.assertRaises(ad.DNSResponseError):
            ad._parse_srv_response(
                packet,
                0x9999,
                "_ldap._tcp.dc._msdcs.akrem.local",
            )

    def test_question_response_qr_flag_required(self):
        packet = bytearray(
            _srv_packet([(0, 100, 389, "DC01.akrem.local")])
        )
        packet[2:4] = (int.from_bytes(packet[2:4], "big") & ~0x8000).to_bytes(
            2,
            "big",
        )
        with self.assertRaises(ad.DNSResponseError):
            ad._parse_srv_response(
                bytes(packet),
                0x1234,
                "_ldap._tcp.dc._msdcs.akrem.local",
            )

    def test_standard_query_opcode_required(self):
        packet = bytearray(
            _srv_packet([(0, 100, 389, "DC01.akrem.local")])
        )
        flags = int.from_bytes(packet[2:4], "big") | (1 << 11)
        packet[2:4] = flags.to_bytes(2, "big")
        with self.assertRaises(ad.DNSResponseError):
            ad._parse_srv_response(
                bytes(packet),
                0x1234,
                "_ldap._tcp.dc._msdcs.akrem.local",
            )

    def test_truncated_udp_response_tc_flag(self):
        packet = _srv_packet([], tc=True)
        with self.assertRaises(ad.DNSResponseError):
            ad._parse_srv_response(
                packet,
                0x1234,
                "_ldap._tcp.dc._msdcs.akrem.local",
            )

    def test_incorrect_echoed_question_name(self):
        packet = _srv_packet(
            [(0, 100, 389, "DC01.akrem.local")],
            echoed_name="wrong.akrem.local",
        )
        with self.assertRaises(ad.DNSResponseError):
            ad._parse_srv_response(
                packet,
                0x1234,
                "_ldap._tcp.dc._msdcs.akrem.local",
            )

    def test_incorrect_echoed_question_type(self):
        packet = _srv_packet(
            [(0, 100, 389, "DC01.akrem.local")],
            echoed_type=1,
        )
        with self.assertRaises(ad.DNSResponseError):
            ad._parse_srv_response(
                packet,
                0x1234,
                "_ldap._tcp.dc._msdcs.akrem.local",
            )

    def test_incorrect_echoed_question_class(self):
        packet = _srv_packet(
            [(0, 100, 389, "DC01.akrem.local")],
            echoed_class=3,
        )
        with self.assertRaises(ad.DNSResponseError):
            ad._parse_srv_response(
                packet,
                0x1234,
                "_ldap._tcp.dc._msdcs.akrem.local",
            )

    def test_invalid_srv_record(self):
        packet = _srv_packet([(0, 100, 0, "")])
        with self.assertRaises(ad.DNSResponseError):
            ad._parse_srv_response(
                packet,
                0x1234,
                "_ldap._tcp.dc._msdcs.akrem.local",
            )

    @patch("checks.ad.random.choices")
    def test_priority_and_weight_selection(self, choices):
        records = [
            ad.SRVRecord(20, 100, 389, "DC20.akrem.local"),
            ad.SRVRecord(10, 10, 389, "DC10-A.akrem.local"),
            ad.SRVRecord(10, 90, 389, "DC10-B.akrem.local"),
        ]
        choices.return_value = [records[2]]
        selected = ad._select_srv_record(records)
        self.assertEqual(selected, records[2])
        candidates = choices.call_args.args[0]
        self.assertEqual(
            [record.target for record in candidates],
            ["DC10-A.akrem.local", "DC10-B.akrem.local"],
        )

    @patch("checks.ad._resolve_ipv4_with_dns", return_value=(["192.168.56.10"], []))
    def test_successful_dc_hostname_resolution(self, resolve_dns):
        result = ad.check_ad_dc_hostname_resolution("DC01.akrem.local")
        self.assertEqual(result.status, Status.PASS)

    @patch("checks.ad._resolve_ipv4_with_dns", return_value=([], ["NXDOMAIN"]))
    def test_failed_dc_hostname_resolution(self, resolve_dns):
        result = ad.check_ad_dc_hostname_resolution("missing.akrem.local")
        self.assertEqual(result.status, Status.FAIL)

    def test_hostname_resolution_skips_without_discovery(self):
        previous = ad._selected_dc_hostname
        ad._selected_dc_hostname = None
        ad._discovered_dc_hostname = None
        try:
            result = ad.check_ad_dc_hostname_resolution()
            self.assertEqual(result.status, Status.SKIP)
        finally:
            ad._selected_dc_hostname = previous

    @patch("checks.ad._get_dns_servers", return_value=["192.168.56.1", "192.168.56.53"])
    @patch("checks.ad._query_dns_srv")
    def test_one_dns_server_fails_another_succeeds(self, query, get_servers):
        query.side_effect = [
            socket.timeout("timed out"),
            [ad.SRVRecord(0, 100, 389, "DC01.akrem.local")],
        ]
        records, failures = ad._discover_srv_records("akrem.local")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].target, "DC01.akrem.local")
        self.assertEqual(len(failures), 1)
        self.assertIn("timed out", failures[0])

    @patch("checks.ad.socket.create_connection")
    def test_dc_services_all_reachable(self, create_connection):
        connection = create_connection.return_value
        results = ad.check_ad_dc_services("DC01.akrem.local")
        self.assertEqual(len(results), 7)
        self.assertTrue(all(result.status is Status.PASS for result in results))
        self.assertEqual(create_connection.call_count, 7)
        self.assertEqual(create_connection.call_args_list[0].args[0], ("DC01.akrem.local", 389))
        connection.close.assert_called()

    @patch("checks.ad.socket.create_connection")
    def test_required_service_refusal_is_fail(self, create_connection):
        create_connection.side_effect = [ConnectionRefusedError("refused")] + [
            OSError("unreachable") for _ in range(6)
        ]
        results = ad.check_ad_dc_services("DC01.akrem.local")
        self.assertEqual(results[0].status, Status.FAIL)
        self.assertIn("refused the connection", results[0].message)
        self.assertEqual(len(results), 7)

    @patch("checks.ad.socket.create_connection")
    def test_optional_service_refusal_is_warning(self, create_connection):
        connection = MagicMock()
        create_connection.side_effect = [
            connection, connection, connection, connection,
            ConnectionRefusedError("refused"), connection, connection,
        ]
        results = ad.check_ad_dc_services("DC01.akrem.local")
        self.assertEqual(results[4].status, Status.WARN)
        self.assertIn("LDAPS", results[4].message)
        self.assertEqual(results[5].status, Status.PASS)
        self.assertEqual(results[6].status, Status.PASS)

    @patch("checks.ad.socket.create_connection", side_effect=socket.timeout("timed out"))
    def test_required_service_timeout_is_fail(self, create_connection):
        results = ad.check_ad_dc_services("DC01.akrem.local")
        self.assertEqual(results[0].status, Status.FAIL)
        self.assertIn("did not respond", results[0].message)
        self.assertEqual(len(results), 7)

    @patch("checks.ad.socket.create_connection")
    def test_services_skip_without_discovered_dc(self, create_connection):
        previous_selected = ad._selected_dc_hostname
        previous_discovered = ad._discovered_dc_hostname
        ad._selected_dc_hostname = None
        ad._discovered_dc_hostname = None
        try:
            results = ad.check_ad_dc_services()
        finally:
            ad._selected_dc_hostname = previous_selected
            ad._discovered_dc_hostname = previous_discovered
        self.assertEqual(len(results), 7)
        self.assertTrue(all(result.status is Status.SKIP for result in results))
        create_connection.assert_not_called()


if __name__ == "__main__":
    unittest.main()
