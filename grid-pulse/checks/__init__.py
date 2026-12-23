"""Registry of grid-pulse's diagnostic groups."""

from runner import CheckSpec, GroupSpec

from checks.local import (
    check_interface_status,
    check_ip_assignment,
)

from checks.gateway import (
    check_default_gateway,
    check_gateway_reachability,
)

from checks.dns import (
    check_dns_configuration,
    check_dns_server_reachability,
    check_dns_resolution,
)

from checks.external import (
    check_internet_reachability,
    check_public_ip_detection,
)

from checks.measurements import (
    check_packet_loss_and_latency,
)

from checks.ports import make_tcp_port_check

from checks.ad import (
    check_ad_domain_resolution,
    check_ad_dc_discovery,
    check_ad_dc_hostname_resolution,
)

from checks.ad_client import (
    check_ad_time_synchronization,
    check_ad_domain_membership,
)


PORT_GROUP_NAME = "Port check"
AD_GROUP_NAME = "Active Directory"


def build_port_group(host: str, port: int) -> GroupSpec:
    """Build a Port Check group using technician-provided input."""
    return GroupSpec(
        PORT_GROUP_NAME,
        [
            CheckSpec(
                "TCP port connectivity",
                make_tcp_port_check(host, port),
            )
        ],
        requires="External",
    )


def build_ad_group() -> GroupSpec:
    """Build the Active Directory diagnostic workflow."""
    return GroupSpec(
        AD_GROUP_NAME,
        [
            CheckSpec(
                "Domain membership",
                check_ad_domain_membership,
            ),
            CheckSpec(
                "AD domain resolution",
                check_ad_domain_resolution,
            ),
            CheckSpec(
                "Domain controller discovery",
                check_ad_dc_discovery,
            ),
            CheckSpec(
                "Domain controller hostname resolution",
                check_ad_dc_hostname_resolution,
            ),
            CheckSpec(
                "Time synchronization",
                check_ad_time_synchronization,
            ),
        ],
        requires="DNS",
    )


CORE_GROUPS = [
    GroupSpec(
        "Local",
        [
            CheckSpec("Network interface status", check_interface_status),
            CheckSpec("IP address assignment", check_ip_assignment),
        ],
    ),

    GroupSpec(
        "Gateway",
        [
            CheckSpec("Default gateway detection", check_default_gateway),
            CheckSpec("Default gateway reachability", check_gateway_reachability),
        ],
        requires="Local",
    ),

    GroupSpec(
        "DNS",
        [
            CheckSpec("DNS server configuration", check_dns_configuration),
            CheckSpec("DNS server reachability", check_dns_server_reachability),
            CheckSpec("DNS resolution", check_dns_resolution),
        ],
        requires="Gateway",
    ),

    build_ad_group(),

    GroupSpec(
        "External",
        [
            CheckSpec("Public IP detection", check_public_ip_detection),
            CheckSpec("Internet reachability", check_internet_reachability),
        ],
        requires="DNS",
    ),

    GroupSpec(
        "Measurements",
        [
            CheckSpec(
                "Packet loss and latency",
                check_packet_loss_and_latency,
            )
        ],
        requires="External",
    ),

    # The menu replaces this placeholder when a target is supplied.
    GroupSpec(
        PORT_GROUP_NAME,
        [
            CheckSpec(
                "TCP port connectivity",
                lambda: __import__("models").CheckResult(
                    "TCP port connectivity",
                    __import__("models").Status.SKIP,
                    "No target was configured.",
                ),
            )
        ],
        requires="External",
    ),
]