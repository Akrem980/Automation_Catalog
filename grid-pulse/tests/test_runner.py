import unittest

from models import CheckResult, Status
from runner import CheckSpec, GroupSpec, run_chain, run_group_isolated


def passing_check(name):
    return CheckResult(name, Status.PASS, "passed")


class IsolatedGroupExecutionTests(unittest.TestCase):

    def test_isolated_group_does_not_execute_required_groups(self):
        calls = []

        local = GroupSpec(
            "Local",
            [
                CheckSpec(
                    "local check",
                    lambda: calls.append("Local")
                    or passing_check("local"),
                )
            ],
        )

        gateway = GroupSpec(
            "Gateway",
            [
                CheckSpec(
                    "gateway check",
                    lambda: calls.append("Gateway")
                    or passing_check("gateway"),
                )
            ],
            requires="Local",
        )

        dns = GroupSpec(
            "DNS",
            [
                CheckSpec(
                    "dns check",
                    lambda: calls.append("DNS")
                    or passing_check("dns"),
                )
            ],
            requires="Gateway",
        )

        results = run_group_isolated(dns)

        self.assertEqual(calls, ["DNS"])
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].name, "DNS")
        self.assertEqual(results[0].status, Status.PASS)

    def test_isolated_group_keeps_internal_fail_fast_behavior(self):
        calls = []

        group = GroupSpec(
            "DNS",
            [
                CheckSpec(
                    "first",
                    lambda: calls.append("first")
                    or CheckResult("first", Status.FAIL, "failed"),
                ),
                CheckSpec(
                    "second",
                    lambda: calls.append("second")
                    or passing_check("second"),
                ),
            ],
            requires="Gateway",
        )

        results = run_group_isolated(group)

        self.assertEqual(calls, ["first"])
        self.assertEqual(
            results[0].checks[1].status,
            Status.SKIP,
        )

    def test_full_chain_still_runs_dependencies_first(self):
        calls = []

        local = GroupSpec(
            "Local",
            [
                CheckSpec(
                    "local",
                    lambda: calls.append("Local")
                    or passing_check("local"),
                )
            ],
        )

        gateway = GroupSpec(
            "Gateway",
            [
                CheckSpec(
                    "gateway",
                    lambda: calls.append("Gateway")
                    or passing_check("gateway"),
                )
            ],
            requires="Local",
        )

        dns = GroupSpec(
            "DNS",
            [
                CheckSpec(
                    "dns",
                    lambda: calls.append("DNS")
                    or passing_check("dns"),
                )
            ],
            requires="Gateway",
        )

        results = run_chain([local, gateway, dns])

        self.assertEqual(
            calls,
            ["Local", "Gateway", "DNS"],
        )

        self.assertEqual(
            [result.name for result in results],
            ["Local", "Gateway", "DNS"],
        )

    def test_full_chain_still_skips_dependents_after_failure(self):
        calls = []

        local = GroupSpec(
            "Local",
            [
                CheckSpec(
                    "local",
                    lambda: calls.append("Local")
                    or CheckResult("local", Status.FAIL, "failed"),
                )
            ],
        )

        gateway = GroupSpec(
            "Gateway",
            [
                CheckSpec(
                    "gateway",
                    lambda: calls.append("Gateway")
                    or passing_check("gateway"),
                )
            ],
            requires="Local",
        )

        results = run_chain([local, gateway])

        self.assertEqual(calls, ["Local"])
        self.assertEqual(
            results[1].checks[0].status,
            Status.SKIP,
        )


if __name__ == "__main__":
    unittest.main()