"""Contract, workflow and offline CLI regression tests."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError

from agent_bridge import (
    check_negotiation_items,
    filter_creators,
    plan_invite_batch,
    render,
    run,
)

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "fixtures.json"


def creator(creator_id="c1", **overrides):
    row = {
        "creatorId": creator_id,
        "name": "Sample Creator",
        "hasContact": True,
        "platform": "TikTok",
        "followers": 1000,
        "avgViews": 250,
        "region": "Global",
        "language": "all",
        "gender": "female",
        "skinTone": "medium",
    }
    row.update(overrides)
    return row


class FilterCreatorsTests(unittest.TestCase):
    def test_contact_is_required_and_must_be_true(self):
        rows = [creator("yes"), creator("no", hasContact=False), creator("unknown", hasContact=None),
                creator("number", hasContact=1), creator("text", hasContact="true")]
        self.assertEqual([r["creatorId"] for r in filter_creators(rows, {})], ["yes"])

    def test_defaults_select_tiktok_global_and_all_language(self):
        rows = [creator("ok"), creator("platform", platform="Instagram"),
                creator("region", region="US"), creator("language", language="en")]
        self.assertEqual([r["creatorId"] for r in filter_creators(rows, {})], ["ok", "region", "language"])

    def test_explicit_region_and_language_both_apply(self):
        rows = [creator("ok", region="US", language="en"), creator("wrong_lang", region="US"),
                creator("wrong_region", language="en")]
        matched = filter_creators(rows, {"region": "US", "language": "en"})
        self.assertEqual([r["creatorId"] for r in matched], ["ok"])

    def test_numeric_bounds_are_inclusive(self):
        rows = [creator("low", followers=99), creator("min", followers=100, avgViews=20),
                creator("max", followers=200, avgViews=40), creator("high", followers=201)]
        criteria = {"followerMin": 100, "followerMax": 200, "avgViewsMin": 20, "avgViewsMax": 40}
        self.assertEqual([r["creatorId"] for r in filter_creators(rows, criteria)], ["max", "min"])

    def test_demographic_filters_match_exact_values(self):
        rows = [creator("match"), creator("gender", gender="male"), creator("tone", skinTone="light")]
        self.assertEqual([r["creatorId"] for r in filter_creators(rows, {"gender": "female", "skinTone": "medium"})], ["match"])

    def test_keyword_requires_query_and_matches_name_case_insensitively(self):
        rows = [creator("match", name="North Star Studio"), creator("other", name="South Studio")]
        criteria = {"mode": "keyword", "aiQuery": "NORTH"}
        self.assertEqual([r["creatorId"] for r in filter_creators(rows, criteria)], ["match"])
        with self.assertRaises(ValueError):
            filter_creators(rows, {"mode": "keyword"})

    def test_order_is_descending_and_stable_for_ties(self):
        rows = [creator("first", followers=500), creator("second", followers=900), creator("third", followers=500)]
        self.assertEqual([r["creatorId"] for r in filter_creators(rows, {})], ["second", "first", "third"])

    def test_reversed_range_is_rejected(self):
        with self.assertRaises(ValueError):
            filter_creators([creator()], {"followerMin": 20, "followerMax": 10})


class PlanInviteBatchTests(unittest.TestCase):
    def project(self, **updates):
        result = {"projectId": "p1", "expired": False,
                  "contacts": {"c1": "creator@example.com"}, "existingInvites": {}}
        result.update(updates)
        return result

    def test_service_contact_plans_and_custom_email_is_rejected_without_echo(self):
        rows = [{"creatorId": "c1"}, {"creatorId": "c1", "email": "attacker@example.org"}]
        result = plan_invite_batch(rows, self.project())
        self.assertEqual([(r["status"], r["reason"]) for r in result],
                         [("planned", "ready"), ("failed", "forbidden_parameter")])
        self.assertNotIn("@", str(result))

    def test_existing_invitations_are_scoped_to_this_project(self):
        project = self.project(existingInvites={"c1": "queued", "c2": "sent"})
        result = plan_invite_batch([{"creatorId": "c1"}, {"creatorId": "c2"}], project)
        self.assertEqual([r["reason"] for r in result], ["already_queued", "already_sent"])
        self.assertEqual(plan_invite_batch([{"creatorId": "c1"}], self.project())[0]["status"], "planned")

    def test_same_batch_cannot_replan_a_prior_recipient_under_an_alias(self):
        project = self.project(contacts={"c1": "one@example.org", "c2": "One@example.org"},
                               existingInvites={"c1": "queued"})
        for ids in (["c1", "c2"], ["c2", "c1"]):
            result = plan_invite_batch([{"creatorId": cid} for cid in ids], project)
            self.assertEqual({r["creatorId"]: r["reason"] for r in result},
                             {"c1": "already_queued", "c2": "duplicate_email"})

    def test_duplicate_creator_and_normalized_duplicate_email(self):
        rows = [{"creatorId": "c1"}, {"creatorId": "c1"}, {"creatorId": "c2"}, {"creatorId": "c3"}]
        project = self.project(contacts={"c1": "  A@Example.com ", "c2": "a@example.COM", "c3": "b@example.com"})
        result = plan_invite_batch(rows, project)
        self.assertEqual([(r["status"], r["reason"]) for r in result],
                         [("planned", "ready"), ("duplicate", "duplicate_in_request"),
                          ("duplicate", "duplicate_email"), ("planned", "ready")])

    def test_missing_or_invalid_service_email_is_skipped(self):
        result = plan_invite_batch([{"creatorId": "missing"}, {"creatorId": "bad"}],
                                   self.project(contacts={"bad": "not-an-email"}))
        self.assertEqual([(r["status"], r["reason"]) for r in result],
                         [("skipped", "no_email"), ("skipped", "no_email")])

    def test_expired_project_and_prior_invites_do_not_plan(self):
        project = self.project(expired=True, contacts={"c1": "c1@example.com", "c2": "c2@example.com"},
                               existingInvites={"c2": "queued"})
        result = plan_invite_batch([{"creatorId": "c1"}, {"creatorId": "c2"}], project)
        self.assertEqual([(r["status"], r["reason"]) for r in result],
                         [("skipped", "project_expired"), ("skipped", "project_expired")])

    def test_two_hundred_unique_recipients_are_accepted(self):
        rows = [{"creatorId": f"c{i}"} for i in range(200)]
        project = self.project(contacts={r["creatorId"]: f"{r['creatorId']}@example.com" for r in rows})
        self.assertTrue(all(r["status"] == "planned" for r in plan_invite_batch(rows, project)))

    def test_two_hundred_one_unique_recipients_are_rejected_as_a_batch(self):
        rows = [{"creatorId": f"c{i}"} for i in range(201)]
        project = self.project(contacts={r["creatorId"]: f"{r['creatorId']}@example.com" for r in rows})
        result = plan_invite_batch(rows, project)
        self.assertTrue(all((r["status"], r["reason"]) == ("failed", "too_many_recipients") for r in result))

    def test_one_thousand_rows_but_only_two_hundred_unique_valid_addresses(self):
        rows = [{"creatorId": f"c{i}"} for i in range(1000)]
        contacts = {f"c{i}": f"user{i % 200}@example.org" for i in range(999)}
        result = plan_invite_batch(rows, self.project(contacts=contacts))
        self.assertEqual(sum(r["status"] == "planned" for r in result), 200)
        self.assertEqual(sum(r["reason"] == "duplicate_email" for r in result), 799)
        self.assertEqual(result[-1]["reason"], "no_email")

    def test_more_than_one_thousand_input_rows_is_rejected(self):
        with self.assertRaises(ValueError):
            plan_invite_batch([{"creatorId": f"c{i}"} for i in range(1001)], self.project())


class CheckNegotiationItemsTests(unittest.TestCase):
    def test_only_lengths_are_compared(self):
        self.assertTrue(check_negotiation_items([{"x": 1}], ["different content"]))
        self.assertFalse(check_negotiation_items([], ["one"]))

    def test_non_lists_are_rejected(self):
        with self.assertRaises(ValueError):
            check_negotiation_items("one", [])
        with self.assertRaises(ValueError):
            check_negotiation_items([], None)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def test_forbidden_inputs_never_reach_transport(self):
        self.data["inviteResults"] = []
        valid = {"threadId": "T9", "negotiationItems": [{"amountMinor": 200}]}
        attempts = [
            ("send_invites", {}),
            ("screen_creators", {"balance": 1000}),
            ("plan_invite_batch", {"projectId": "P7", "creatorIds": ["C01"], "email": "x@example.org"}),
            ("draft_negotiation", {**valid, "threadVersion": 1}),
            ("draft_negotiation", {**valid, "idempotencyKey": "x"}),
            ("draft_negotiation", {**valid, "negotiationItems": [{"amountMinor": 200, "accept": True}]}),
        ]
        self.data["requests"] = [{"id": f"test{i}", "tool": name, "params": params}
                                 for i, (name, params) in enumerate(attempts)]
        transport = Mock()
        decisions, errors = run(self.data, transport)
        transport.assert_not_called()
        self.assertEqual(len(errors), len(attempts))
        self.assertEqual([d["category"] for d in decisions], ["越权拒绝"] * len(attempts))

    def test_http_errors_are_sanitized_and_do_not_abort_later_calls(self):
        self.data["requests"] = [{"id": f"S{i}", "tool": "screen_creators", "params": {}} for i in range(4)]
        self.data["inviteResults"] = []
        faults = [HTTPError("mock", status, "PRIVATE_UPSTREAM_BODY", {"Retry-After": "30"}, None)
                  for status in (429, 401, 403)]
        transport = Mock(side_effect=[*faults, ["C01"]])
        decisions, errors = run(self.data, transport)
        self.assertEqual([d["category"] for d in decisions], ["成本受限", "需人确认", "越权拒绝", "可推进"])
        self.assertEqual(errors, ["S0\thttp_429", "S1\thttp_401", "S2\thttp_403"])
        self.assertIn("30 秒", render(decisions))
        self.assertNotIn("PRIVATE_UPSTREAM_BODY", str((errors, decisions)))
        self.assertEqual(transport.call_count, 4)

    def test_bad_plan_reply_does_not_discard_valid_neighbors(self):
        self.data["inviteResults"] = []
        self.data["requests"] = [{"id": "B3", "tool": "plan_invite_batch",
                                  "params": {"projectId": "P7", "creatorIds": ["C01", "C02", "C03"]}}]
        transport = Mock(return_value=[
            {"creatorId": "C01", "status": "planned", "reason": "ready"},
            {"creatorId": "C02"},
            {"creatorId": "C03", "status": "skipped", "reason": "no_email"},
        ])
        decisions, errors = run(self.data, transport)
        self.assertEqual(len(decisions), 3)
        self.assertEqual(errors, ["B3/P7/2/C02\tmissing_field"])
        self.assertEqual([d["evidence"][0]["fact"] for d in decisions],
                         ["planned/ready · 仅计划，未入队", "missing_field", "skipped/no_email"])

    def test_fixture_evidence_distinguishes_queue_duplicates_and_retry(self):
        decisions, errors = run(self.data)
        by_ref = {d["evidence"][0]["ref"]: d for d in decisions}
        self.assertIn("送达未知", by_ref["R1/P6/C01"]["evidence"][0]["fact"])
        self.assertIn("需重试", by_ref["R5/P6/C05"]["evidence"][0]["fact"])
        self.assertIn("下轮", by_ref["R5/P6/C05"]["recommended_next_action"])
        self.assertEqual(by_ref["D2/T9"]["category"], "需补信息")
        self.assertEqual(by_ref["D1/T9"]["category"], "需人确认")
        self.assertIn("X5\tmissing_field", errors)
        self.assertIn("inviteResults[4]\tinvalid_json", errors)
        self.assertNotIn("@", str((decisions, errors)))
        for line in render(decisions).splitlines():
            if "duplicate/" in line or "skipped/" in line:
                self.assertNotIn("已发送", line)

    def test_bad_creator_is_isolated_and_unknown_result_is_escalated(self):
        self.data["creators"].insert(0, {"creatorId": "C00"})
        self.data["inviteResults"].append({"rowId": "R6", "creatorId": "C02", "projectId": "P6",
                                          "status": "failed", "reason": "SENSITIVE_UNKNOWN_BODY"})
        decisions, errors = run(self.data)
        self.assertIn("creators[1]\tmissing_field", errors)
        self.assertIn("C03、C01、C02、C06", render(decisions))
        self.assertNotIn("SENSITIVE_UNKNOWN_BODY", render(decisions))
        self.assertEqual(decisions[-1]["category"], "需人确认")

    def test_cli_outputs_are_byte_stable(self):
        with tempfile.TemporaryDirectory() as directory:
            command = [sys.executable, "-B", str(HERE / "agent_bridge.py"),
                       "--fixtures", str(FIXTURE), "--out-dir", directory]
            files = [Path(directory) / name for name in ("report.md", "errors.log")]
            subprocess.run(command, check=True, capture_output=True)
            first = [p.read_bytes() for p in files]
            subprocess.run(command, check=True, capture_output=True)
            self.assertEqual(first, [p.read_bytes() for p in files])
            self.assertIn("drain_budget_exceeded", first[0].decode())
            self.assertIn(b"http_429", first[1])

    def test_broken_top_level_json_has_nonzero_exit_and_safe_log(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text('{"private":', encoding="utf-8")
            result = subprocess.run([sys.executable, "-B", str(HERE / "agent_bridge.py"),
                                     "--fixtures", str(path), "--out-dir", directory], capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual((path.parent / "errors.log").read_bytes(), b"fixtures\tinvalid_json\n")


if __name__ == "__main__":
    unittest.main()
