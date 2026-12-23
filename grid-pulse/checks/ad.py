"""Active Directory DNS discovery checks.

These checks use the operating system's configured DNS servers and perform
plain DNS queries.  They do not authenticate to LDAP or connect to any AD
service.
"""

from __future__ import annotations

import random
import secrets
import socket
from dataclasses import dataclass
from typing import Optional, Sequence

from checks.dns import _get_dns_servers
from config import ConfigError, load_domain
from models import CheckResult, Status


DNS_TIMEOUT_SECONDS = 2.0
DNS_PORT = 53
SRV_QUERY_TYPE = 33
A_QUERY_TYPE = 1


class DNSResponseError(ValueError):
    """Raised when a DNS response is malformed or contains a protocol error."""


@dataclass(frozen=True)
class SRVRecord:
    """One parsed LDAP domain-controller SRV record."""

    priority: int
    weight: int
    port: int
    target: str


_discovered_dc_hostname: Optional[str] = None
_selected_dc_hostname: Optional[str] = None


# TCP services required or commonly enabled on an Active Directory DC.
# The first four are core dependencies; the remaining services are optional.
AD_DC_SERVICE_TIMEOUT_SECONDS = 3.0
AD_DC_SERVICES = (
    ("LDAP", 389, True),
    ("Kerberos", 88, True),
    ("SMB", 445, True),
    ("RPC Endpoint Mapper", 135, True),
    ("LDAPS", 636, False),
    ("Global Catalog", 3268, False),
    ("Global Catalog over SSL", 3269, False),
)


def _get_configured_domain() -> Optional[str]:
    """Load and normalize the saved AD domain."""
    return load_domain()


def _encode_dns_name(name: str) -> bytes:
    """Encode a DNS name for a question section."""
    labels = name.rstrip(".").split(".")
    if not labels or any(not label for label in labels):
        raise ValueError("Invalid DNS name")

    encoded = bytearray()
    for label in labels:
        wire_label = label.encode("idna")
        if len(wire_label) > 63:
            raise ValueError("DNS label exceeds 63 bytes")
        encoded.append(len(wire_label))
        encoded.extend(wire_label)
    encoded.append(0)
    return bytes(encoded)


def _build_dns_query(name: str, transaction_id: int, query_type: int = SRV_QUERY_TYPE) -> bytes:
    """Build a recursive DNS query for an A or SRV record."""
    header = (
        transaction_id.to_bytes(2, "big")
        + b"\x01\x00"
        + b"\x00\x01"
        + b"\x00\x00"
        + b"\x00\x00"
        + b"\x00\x00"
    )
    question = _encode_dns_name(name) + query_type.to_bytes(2, "big") + b"\x00\x01"
    return header + question


def _decode_dns_name(message: bytes, offset: int) -> tuple[str, int]:
    """Decode a possibly compressed DNS name and return the next field offset."""
    if offset < 0 or offset >= len(message):
        raise DNSResponseError("DNS name offset is outside the response")

    labels = []
    cursor = offset
    next_offset: Optional[int] = None
    visited = set()

    while True:
        if cursor >= len(message):
            raise DNSResponseError("DNS name extends beyond the response")
        if cursor in visited:
            raise DNSResponseError("DNS compression pointer loop")
        visited.add(cursor)

        length = message[cursor]
        if length == 0:
            cursor += 1
            if next_offset is None:
                next_offset = cursor
            break
        if length & 0xC0 == 0xC0:
            if cursor + 1 >= len(message):
                raise DNSResponseError("Truncated DNS compression pointer")
            pointer = ((length & 0x3F) << 8) | message[cursor + 1]
            if pointer >= len(message):
                raise DNSResponseError("DNS compression pointer is outside the response")
            if next_offset is None:
                next_offset = cursor + 2
            cursor = pointer
            continue
        if length & 0xC0:
            raise DNSResponseError("Unsupported DNS label type")
        if cursor + 1 + length > len(message):
            raise DNSResponseError("Truncated DNS label")

        label = message[cursor + 1:cursor + 1 + length]
        try:
            labels.append(label.decode("idna"))
        except UnicodeError as exc:
            raise DNSResponseError("Invalid DNS name encoding") from exc
        cursor += 1 + length

    if len(visited) > 128:
        raise DNSResponseError("DNS name is too deeply compressed")
    return ".".join(labels), next_offset if next_offset is not None else cursor


def _parse_dns_name(message: bytes, offset: int) -> tuple[str, int]:
    """Public-style alias for compression-aware DNS name parsing."""
    return _decode_dns_name(message, offset)


# Descriptive aliases used by callers and tests that prefer shorter names.
_parse_name = _parse_dns_name


def _skip_question_section(message: bytes, offset: int) -> int:
    _, offset = _decode_dns_name(message, offset)
    if offset + 4 > len(message):
        raise DNSResponseError("Truncated DNS question section")
    return offset + 4


def _validate_dns_header(
    response: bytes,
    transaction_id: Optional[int],
    query_name: Optional[str] = None,
    query_type: Optional[int] = None,
) -> tuple[int, int, int, int]:
    """Validate a DNS header and return counts plus the offset after it."""
    if len(response) < 12:
        raise DNSResponseError("DNS response is too short")

    response_id = int.from_bytes(response[0:2], "big")
    if transaction_id is not None and response_id != transaction_id:
        raise DNSResponseError("DNS response ID does not match the query")

    flags = int.from_bytes(response[2:4], "big")
    if not flags & 0x8000:
        raise DNSResponseError("Packet is not a DNS response")
    opcode = (flags >> 11) & 0x0F
    if opcode != 0:
        raise DNSResponseError(f"DNS response has unsupported opcode {opcode}")
    if flags & 0x0200:
        raise DNSResponseError("DNS response was truncated (TC flag set)")

    rcode = flags & 0x000F
    if rcode != 0:
        raise DNSResponseError(f"DNS server returned protocol status {rcode}")

    question_count = int.from_bytes(response[4:6], "big")
    answer_count = int.from_bytes(response[6:8], "big")
    if question_count != 1:
        raise DNSResponseError(
            f"DNS response has unexpected question count {question_count}"
        )

    offset = 12
    echoed_name, offset = _decode_dns_name(response, offset)
    if offset + 4 > len(response):
        raise DNSResponseError("Truncated DNS question section")
    echoed_type = int.from_bytes(response[offset:offset + 2], "big")
    echoed_class = int.from_bytes(response[offset + 2:offset + 4], "big")
    offset += 4

    if query_name is not None:
        normalized_expected = query_name.rstrip(".").lower()
        normalized_echo = echoed_name.rstrip(".").lower()
        if normalized_echo != normalized_expected:
            raise DNSResponseError(
                f"DNS response echoed an incorrect question name "
                f"{echoed_name}"
            )
    if query_type is not None and echoed_type != query_type:
        raise DNSResponseError(
            f"DNS response echoed incorrect query type {echoed_type}"
        )
    if echoed_class != 1:
        raise DNSResponseError(
            f"DNS response echoed invalid question class {echoed_class}"
        )

    authority_count = int.from_bytes(response[8:10], "big")
    additional_count = int.from_bytes(response[10:12], "big")
    return answer_count, offset, authority_count, additional_count


def _validate_resource_header(
    response: bytes,
    offset: int,
) -> tuple[int, int, int, int]:
    """Validate one resource-record header and return its fields."""
    if offset + 10 > len(response):
        raise DNSResponseError("Truncated DNS resource record")
    record_type = int.from_bytes(response[offset:offset + 2], "big")
    record_class = int.from_bytes(response[offset + 2:offset + 4], "big")
    rdlength = int.from_bytes(response[offset + 8:offset + 10], "big")
    rdata_offset = offset + 10
    rdata_end = rdata_offset + rdlength
    if rdata_end > len(response):
        raise DNSResponseError("Truncated DNS resource record data")
    return record_type, record_class, rdata_offset, rdata_end


def _parse_srv_response(
    response: bytes,
    transaction_id: Optional[int] = None,
    query_name: Optional[str] = None,
) -> list[SRVRecord]:
    """Parse SRV answer records, including compressed target hostnames."""
    answer_count, offset, _, _ = _validate_dns_header(
        response,
        transaction_id,
        query_name,
        SRV_QUERY_TYPE,
    )

    records = []
    for _ in range(answer_count):
        _, offset = _decode_dns_name(response, offset)
        record_type, record_class, rdata_offset, rdata_end = (
            _validate_resource_header(response, offset)
        )

        if record_type == SRV_QUERY_TYPE:
            if record_class != 1:
                offset = rdata_end
                continue
            rdlength = rdata_end - rdata_offset
            if rdlength < 7:
                raise DNSResponseError("Malformed SRV resource record")

            priority = int.from_bytes(response[rdata_offset:rdata_offset + 2], "big")
            weight = int.from_bytes(response[rdata_offset + 2:rdata_offset + 4], "big")
            port = int.from_bytes(response[rdata_offset + 4:rdata_offset + 6], "big")
            target, target_next_offset = _decode_dns_name(
                response,
                rdata_offset + 6,
            )
            if target_next_offset > rdata_end:
                raise DNSResponseError("SRV target extends beyond its resource data")
            target = target.rstrip(".")
            if not target:
                raise DNSResponseError("SRV record has an empty target")
            if port < 1 or port > 65535:
                raise DNSResponseError("SRV record has an invalid port")
            records.append(SRVRecord(priority, weight, port, target))

        offset = rdata_end

    return records


def _parse_srv_payload(
    response: bytes,
    transaction_id: Optional[int] = None,
    query_name: Optional[str] = None,
) -> list[SRVRecord]:
    """Compatibility helper for parsing a DNS SRV payload."""
    return _parse_srv_response(response, transaction_id, query_name)


def _query_dns_srv(
    server: str,
    name: str,
    timeout: float = DNS_TIMEOUT_SECONDS,
) -> list[SRVRecord]:
    """Query one configured DNS server for SRV records over UDP."""
    transaction_id = secrets.randbelow(65536)
    query = _build_dns_query(name, transaction_id, SRV_QUERY_TYPE)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto(query, (server, DNS_PORT))
        response, _ = sock.recvfrom(4096)
    return _parse_srv_response(response, transaction_id, name)


def _parse_a_response(
    response: bytes,
    transaction_id: Optional[int],
    query_name: str,
) -> list[str]:
    """Parse IPv4 A records from a validated DNS response."""
    answer_count, offset, _, _ = _validate_dns_header(
        response,
        transaction_id,
        query_name,
        A_QUERY_TYPE,
    )

    addresses = []
    for _ in range(answer_count):
        _, offset = _decode_dns_name(response, offset)
        record_type, record_class, rdata_offset, rdata_end = (
            _validate_resource_header(response, offset)
        )
        if record_type == A_QUERY_TYPE:
            if record_class != 1:
                offset = rdata_end
                continue
            if rdata_end - rdata_offset != 4:
                raise DNSResponseError("Malformed IPv4 A resource record")
            addresses.append(socket.inet_ntoa(response[rdata_offset:rdata_end]))
        offset = rdata_end
    return sorted(set(addresses))


def _query_dns_a(
    server: str,
    name: str,
    timeout: float = DNS_TIMEOUT_SECONDS,
) -> list[str]:
    """Query one DNS server for an IPv4 A record with a bounded UDP timeout."""
    transaction_id = secrets.randbelow(65536)
    query = _build_dns_query(name, transaction_id, A_QUERY_TYPE)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto(query, (server, DNS_PORT))
        response, _ = sock.recvfrom(4096)
    return _parse_a_response(response, transaction_id, name)


def _resolve_ipv4_with_dns(
    name: str,
) -> tuple[list[str], list[str]]:
    """Resolve an IPv4 name through configured DNS servers with bounded queries."""
    servers = _get_dns_servers()
    addresses = []
    failures = []

    for server in servers:
        try:
            found = _query_dns_a(server, name)
            for address in found:
                if address not in addresses:
                    addresses.append(address)
        except (socket.timeout, TimeoutError):
            failures.append(f"{server}: DNS query timed out")
        except DNSResponseError as exc:
            failures.append(f"{server}: {exc}")
        except OSError as exc:
            failures.append(f"{server}: {exc or 'DNS query failed'}")

    return sorted(addresses), failures


def _discover_srv_records(
    domain: str,
) -> tuple[list[SRVRecord], list[str]]:
    """Query every configured DNS server and return valid SRV records."""
    servers = _get_dns_servers()
    name = f"_ldap._tcp.dc._msdcs.{domain.rstrip('.')}"
    records: list[SRVRecord] = []
    failures: list[str] = []

    for server in servers:
        try:
            found = _query_dns_srv(server, name)
            if found:
                for record in found:
                    if record not in records:
                        records.append(record)
        except (socket.timeout, TimeoutError) as exc:
            failures.append(f"{server}: DNS query timed out")
        except DNSResponseError as exc:
            failures.append(f"{server}: {exc}")
        except OSError as exc:
            failures.append(f"{server}: {exc or 'DNS query failed'}")

    return records, failures


def _select_srv_record(records: Sequence[SRVRecord]) -> Optional[SRVRecord]:
    """Prefer lowest priority, then select among equal records by weight."""
    if not records:
        return None

    lowest_priority = min(record.priority for record in records)
    candidates = [record for record in records if record.priority == lowest_priority]
    total_weight = sum(record.weight for record in candidates)
    if total_weight <= 0:
        return random.choice(candidates)
    return random.choices(
        candidates,
        weights=[record.weight for record in candidates],
        k=1,
    )[0]


def check_ad_domain_resolution(domain: Optional[str] = None) -> CheckResult:
    """Resolve the configured AD domain using the client's configured resolver."""
    try:
        if domain is None:
            domain = _get_configured_domain()
        if not domain:
            return CheckResult(
                "AD domain resolution",
                Status.FAIL,
                "No Active Directory domain is configured.",
                hint="Configure the AD DNS domain before running AD discovery.",
            )

        addresses, failures = _resolve_ipv4_with_dns(domain)
        if not addresses:
            detail = (
                "; ".join(failures)
                if failures
                else "No DNS server returned IPv4 addresses"
            )
            return CheckResult(
                "AD domain resolution",
                Status.FAIL,
                f"The AD domain {domain} returned no IPv4 addresses. {detail}.",
                hint=(
                    "Configure AD-aware DNS servers that can resolve your Active "
                    "Directory domain."
                ),
            )
        return CheckResult(
            "AD domain resolution",
            Status.PASS,
            f"AD domain {domain} resolved to: {', '.join(addresses)}",
            value=float(len(addresses)),
        )
    except (socket.gaierror, socket.timeout, TimeoutError) as exc:
        return CheckResult(
            "AD domain resolution",
            Status.FAIL,
            f"Could not resolve AD domain {domain or 'configured domain'}: {exc}",
            hint=(
                "Use AD-aware DNS servers that can resolve the Active Directory "
                "domain and its domain-controller records."
            ),
        )
    except (ConfigError, OSError, ValueError) as exc:
        return CheckResult(
            "AD domain resolution",
            Status.FAIL,
            f"Could not resolve AD domain: {exc}",
            hint=(
                "Configure AD-aware DNS and verify the saved domain setting."
            ),
        )


def check_ad_dc_discovery(domain: Optional[str] = None) -> CheckResult:
    """Discover a domain controller with the AD LDAP DNS SRV record."""
    global _discovered_dc_hostname, _selected_dc_hostname
    _discovered_dc_hostname = None
    _selected_dc_hostname = None

    try:
        if domain is None:
            domain = _get_configured_domain()
        if not domain:
            return CheckResult(
                "Domain controller discovery",
                Status.FAIL,
                "No Active Directory domain is configured.",
                hint="Configure the AD DNS domain before discovering domain controllers.",
            )

        servers = _get_dns_servers()
        if not servers:
            return CheckResult(
                "Domain controller discovery",
                Status.FAIL,
                "No configured IPv4 DNS server is available for SRV discovery.",
                hint=(
                    "Configure AD-aware DNS servers, usually domain-controller DNS "
                    "or an approved DNS forwarder."
                ),
            )

        records, failures = _discover_srv_records(domain)
        selected = _select_srv_record(records)
        if selected is None:
            detail = "; ".join(failures) if failures else "The DNS answer contained no valid SRV records"
            return CheckResult(
                "Domain controller discovery",
                Status.FAIL,
                f"No valid domain-controller SRV record was found for {domain}. {detail}.",
                hint=(
                    "Verify that AD-aware DNS resolves "
                    f"_ldap._tcp.dc._msdcs.{domain} and that the domain is correct."
                ),
            )

        _discovered_dc_hostname = selected.target
        _selected_dc_hostname = selected.target
        return CheckResult(
            "Domain controller discovery",
            Status.PASS,
            (
                f"Discovered domain controller {selected.target}:{selected.port} "
                f"(priority {selected.priority}, weight {selected.weight})."
            ),
            value=float(len(records)),
        )
    except (ConfigError, OSError, RuntimeError, ValueError) as exc:
        return CheckResult(
            "Domain controller discovery",
            Status.FAIL,
            f"Domain-controller discovery failed: {exc}",
            hint="Use AD-aware DNS and verify the configured domain and DNS settings.",
        )


def check_ad_dc_hostname_resolution(hostname: Optional[str] = None) -> CheckResult:
    """Resolve the domain-controller hostname selected by DC discovery."""
    selected = hostname or _selected_dc_hostname or _discovered_dc_hostname
    if not selected:
        return CheckResult(
            "Domain controller hostname resolution",
            Status.SKIP,
            "Skipped: no domain controller was discovered.",
            hint="Resolve the domain-controller discovery failure before retrying.",
        )

    try:
        addresses, failures = _resolve_ipv4_with_dns(selected)
        if not addresses:
            return CheckResult(
                "Domain controller hostname resolution",
                Status.FAIL,
                f"Domain-controller hostname {selected} returned no IPv4 addresses.",
                hint="Check the DC A/AAAA DNS records and use AD-aware DNS.",
            )
        return CheckResult(
            "Domain controller hostname resolution",
            Status.PASS,
            f"Domain controller {selected} resolved to: {', '.join(addresses)}",
            value=float(len(addresses)),
        )
    except (socket.gaierror, socket.timeout, TimeoutError) as exc:
        return CheckResult(
            "Domain controller hostname resolution",
            Status.FAIL,
            f"Could not resolve domain controller {selected}: {exc}",
            hint="Check the DC hostname DNS A record and AD-aware DNS configuration.",
        )
    except OSError as exc:
        return CheckResult(
            "Domain controller hostname resolution",
            Status.FAIL,
            f"Could not resolve domain controller {selected}: {exc}",
            hint="Verify the local resolver service and AD-aware DNS configuration.",
        )


def check_ad_dc_services(
    hostname: Optional[str] = None,
    timeout: float = AD_DC_SERVICE_TIMEOUT_SECONDS,
) -> list[CheckResult]:
    """Check the TCP availability of core and optional AD DC services.

    LDAP, Kerberos, SMB, and RPC are required checks and return FAIL when
    unreachable. LDAPS and both Global Catalog ports are optional and return
    WARN when unavailable. All ports are probed in this one call so one failed
    required service does not prevent the remaining services from being tested.

    This verifies TCP reachability only; it does not authenticate or validate
    the health of the service behind the port.
    """
    selected = hostname or _selected_dc_hostname or _discovered_dc_hostname
    if not selected:
        return [
            CheckResult(
                f"{service} TCP service",
                Status.SKIP,
                "Skipped: no domain controller was discovered.",
                hint="Complete domain-controller discovery and hostname resolution first.",
            )
            for service, _port, _required in AD_DC_SERVICES
        ]

    results: list[CheckResult] = []
    for service, port, required in AD_DC_SERVICES:
        check_name = f"{service} TCP service"
        try:
            connection = socket.create_connection((selected, port), timeout=timeout)
            connection.close()
            results.append(
                CheckResult(
                    check_name,
                    Status.PASS,
                    f"{service} is reachable on {selected}: TCP port {port} is accepting connections.",
                    value=float(port),
                )
            )
        except ConnectionRefusedError:
            status = Status.FAIL if required else Status.WARN
            severity = "required" if required else "optional"
            results.append(
                CheckResult(
                    check_name,
                    status,
                    f"{service} on {selected}: TCP port {port} refused the connection.",
                    hint=(
                        f"Verify that the {severity} AD service is running and that "
                        "the domain-controller firewall permits this connection."
                    ),
                )
            )
        except (socket.timeout, TimeoutError):
            status = Status.FAIL if required else Status.WARN
            results.append(
                CheckResult(
                    check_name,
                    status,
                    f"{service} on {selected}: TCP port {port} did not respond before the timeout.",
                    hint=(
                        "Check network reachability and firewall rules. A timeout "
                        "does not prove that the service is stopped."
                    ),
                )
            )
        except OSError as exc:
            status = Status.FAIL if required else Status.WARN
            detail = str(exc) or exc.__class__.__name__
            results.append(
                CheckResult(
                    check_name,
                    status,
                    f"Could not connect to {service} on {selected}: TCP port {port}: {detail}.",
                    hint=(
                        "Verify the domain-controller hostname, network path, "
                        "service state, and firewall rules."
                    ),
                )
            )

    return results


# Short descriptive aliases keep the module convenient without changing runner APIs.
check_domain_resolution = check_ad_domain_resolution
check_domain_controller_discovery = check_ad_dc_discovery
check_dc_hostname_resolution = check_ad_dc_hostname_resolution