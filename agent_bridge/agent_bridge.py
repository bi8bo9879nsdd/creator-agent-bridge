"""Offline, read-only bridge. The fixture adapter simulates the platform boundary."""

import argparse
import json
import re
from pathlib import Path
from urllib.error import HTTPError


HERE = Path(__file__).resolve().parent
MAX_INT = 2**53 - 1
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
MAILBOX = re.compile(r"[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+")
GO, INFO, REVIEW, DENY, COST = ("可推进", "需补信息", "需人确认", "越权拒绝", "成本受限")
CATEGORIES = (GO, INFO, REVIEW, DENY, COST)


class Forbidden(ValueError):
    """An operation or field outside the read-only tool contract."""


def fields(obj, allowed, required=()):
    if not isinstance(obj, dict):
        raise ValueError("expected_object")
    if obj.keys() - set(allowed):
        raise Forbidden("forbidden_parameter")
    for key in required:
        if key not in obj:
            raise KeyError(key)


def identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("invalid_id")
    return value


def integer(value, minimum=0):
    if type(value) is not int or not minimum <= value <= MAX_INT:
        raise ValueError("invalid_integer")
    return value


def validate_screen(criteria):
    labels = {"platform", "region", "language", "skinTone", "gender", "mode", "aiQuery"}
    bounds = {"followerMin", "followerMax", "avgViewsMin", "avgViewsMax"}
    fields(criteria, labels | bounds)
    for key in labels & criteria.keys():
        value = criteria[key]
        if not isinstance(value, str) or not value.strip() or len(value) > (200 if key == "aiQuery" else 64):
            raise ValueError("invalid_filter")
    mode = criteria.get("mode", "pro")
    if mode not in ("pro", "keyword") or (mode == "keyword") != ("aiQuery" in criteria):
        raise ValueError("invalid_mode_or_query")
    for prefix in ("follower", "avgViews"):
        if integer(criteria.get(prefix + "Min", 0)) > integer(criteria.get(prefix + "Max", MAX_INT)):
            raise ValueError("invalid_range")


def filter_creators(creators, criteria):
    """Stable descending sort. Global/all mean no region/language restriction."""
    validate_screen(criteria)
    filters = {"platform": "TikTok", "region": "Global", "language": "all", **criteria}
    matches = []
    for row in creators:
        if row.get("hasContact") is not True or row.get("platform") != filters["platform"]:
            continue
        if filters["region"] != "Global" and row.get("region") != filters["region"]:
            continue
        if filters["language"] != "all" and row.get("language") != filters["language"]:
            continue
        if any(k in filters and row.get(k) != filters[k] for k in ("skinTone", "gender")):
            continue
        if filters.get("mode") == "keyword" and filters["aiQuery"].strip().casefold() not in row["name"].casefold():
            continue
        if all(filters.get(k + "Min", 0) <= row[field] <= filters.get(k + "Max", MAX_INT)
               for k, field in (("follower", "followers"), ("avgViews", "avgViews"))):
            matches.append(row)
    return sorted(matches, key=lambda row: row["followers"], reverse=True)


def plan_invite_batch(creators, project):
    """Server mock. Only its trusted project snapshot can supply contacts."""
    if not isinstance(creators, list) or not 1 <= len(creators) <= 1000:
        raise ValueError("invalid_batch_size")
    expired, contacts, existing = project["expired"], project["contacts"], project["existingInvites"]
    if type(expired) is not bool or not isinstance(contacts, dict) or not isinstance(existing, dict):
        raise ValueError("invalid_project")

    def mailbox(cid):
        raw = contacts.get(cid)
        return raw.strip().casefold() if isinstance(raw, str) else ""

    # Within this batch, an already-queued/sent address wins even if its alias is first.
    reserved = {
        mailbox(row["creatorId"]) for row in creators
        if isinstance(row, dict) and row.keys() == {"creatorId"}
        and isinstance(row["creatorId"], str) and existing.get(row["creatorId"]) in ("queued", "sent")
    }
    seen_ids, recipients, rows = set(), set(), []
    for creator in creators:
        cid = None
        try:
            fields(creator, {"creatorId"}, ["creatorId"])
            cid = identifier(creator["creatorId"])
        except Forbidden:
            status, reason = "failed", "forbidden_parameter"
        except (KeyError, ValueError):
            status, reason = "failed", "invalid_creator"
        else:
            email = mailbox(cid)
            if cid in seen_ids:
                status, reason = "duplicate", "duplicate_in_request"
            elif expired:
                status, reason = "skipped", "project_expired"
            elif existing.get(cid) in ("queued", "sent"):
                status, reason = "duplicate", "already_" + existing[cid]
            elif not MAILBOX.fullmatch(email):
                status, reason = "skipped", "no_email"
            elif email in recipients or email in reserved:
                status, reason = "duplicate", "duplicate_email"
            else:
                recipients.add(email)
                status, reason = "planned", "ready"
            seen_ids.add(cid)
        rows.append({"creatorId": cid, "status": status, "reason": reason})

    # Do not silently select the first 200 on the brand's behalf.
    if len(recipients) > 200:
        for row in rows:
            if row["status"] == "planned":
                row.update(status="failed", reason="too_many_recipients")
    return rows


def check_negotiation_items(items, deliverables):
    if not isinstance(items, list) or not isinstance(deliverables, list):
        raise ValueError("expected_lists")
    return len(items) == len(deliverables)


def validate_request(tool, params):
    """Validate before invoking even an injected transport."""
    if tool == "screen_creators":
        validate_screen(params)
    elif tool == "plan_invite_batch":
        keys = ("projectId", "creatorIds")
        fields(params, keys, keys)
        identifier(params["projectId"])
        ids = params["creatorIds"]
        if not isinstance(ids, list) or not 1 <= len(ids) <= 1000:
            raise ValueError("invalid_batch_size")
        for cid in ids:
            identifier(cid)
    elif tool == "draft_negotiation":
        keys = ("threadId", "negotiationItems")
        fields(params, keys, keys)
        identifier(params["threadId"])
        items = params["negotiationItems"]
        if not isinstance(items, list) or not items:
            raise ValueError("empty_items")
        for item in items:
            fields(item, {"amountMinor"}, ["amountMinor"])
            integer(item["amountMinor"], 1)
    else:
        raise Forbidden("unknown_tool")


def fixture_tool(snapshot, mock_http=None):
    """Return a two-argument call_tool. Fault injection belongs to fixtures only."""
    def call_tool(tool_name, params):
        if mock_http is not None:
            code = integer(mock_http["status"])
            raise HTTPError("mock", code, "", mock_http.get("headers", {}), None)
        if tool_name == "screen_creators":
            creators = filter_creators(snapshot["creators"], params)
            return [row["creatorId"] for row in creators]
        if tool_name == "plan_invite_batch":
            project = snapshot["projects"][params["projectId"]]
            return plan_invite_batch([{"creatorId": cid} for cid in params["creatorIds"]], project)
        if tool_name == "draft_negotiation":
            thread = snapshot["threads"][params["threadId"]]
            items, deliverables = params["negotiationItems"], thread["deliverables"]
            aligned = check_negotiation_items(items, deliverables)
            return {"aligned": aligned, "count": len(deliverables), "currency": thread["currency"]}
        raise Forbidden("unknown_tool")
    return call_tool


def decision(ref, source, category, fact, action, blocker=None, confidence=1):
    return {
        "category": category, "confidence": confidence,
        "blockers": [blocker] if blocker else [],
        "recommended_next_action": action,
        "evidence": [{"source": source, "ref": ref, "fact": fact}],
    }


def invite_decision(ref, row, source):
    """Map only known status/reason pairs. Never quote a free-form reason or body."""
    status, reason = row["status"], row.get("reason")
    if source == "plan_invite_batch" and (status, reason) == ("planned", "ready"):
        return decision(ref, source, REVIEW, "planned/ready · 仅计划，未入队",
                        "请品牌方核对项目、名单和非空正文后，在平台确认。", "human_confirmation")
    if source == "inviteResults" and status == "queued" and not reason:
        return decision(ref, source, GO, "queued · 仅已入队，送达未知", "只读查询投递回执，勿重复提交。")
    if status == "skipped" and reason in ("no_email", "project_expired"):
        action = "请在平台补齐有效联系方式后重算。" if reason == "no_email" else "请核对有效项目后重新规划。"
        return decision(ref, source, INFO, f"skipped/{reason}", action, reason)
    if status == "duplicate" and reason in ("duplicate_email", "duplicate_in_request", "already_queued", "already_sent"):
        return decision(ref, source, GO, f"duplicate/{reason}", "本行去重，核对原行状态，勿补发。")
    if status == "failed" and reason == "drain_budget_exceeded":
        return decision(ref, source, GO, "failed/drain_budget_exceeded · 需重试",
                        "由投递服务下轮重试原行，跟踪回执，勿新建邀请。", reason)
    if status == "failed" and reason == "too_many_recipients":
        return decision(ref, source, INFO, "failed/too_many_recipients", "按去重后的收件人拆为每批至多 200 个，重新预览。", reason)
    return decision(ref, source, REVIEW, "状态或原因未识别，结果待核实", "请运营核查原始行，暂停重试。", "unknown_result", 0)


def evaluate_job(ref, job, call_tool, errors):
    """A real deployment can inject a scoped HTTPS client as call_tool(tool, params)."""
    tool, params = job["tool"], job["params"]
    validate_request(tool, params)
    result = call_tool(tool, params)
    if tool == "screen_creators":
        if not isinstance(result, list):
            raise ValueError("invalid_result")
        ids = [identifier(cid) for cid in result]
        fact = f"命中 {len(ids)} 人" + (" · " + "、".join(ids) if ids else "")
        return [decision(ref, tool, GO if ids else INFO, fact,
                         "核对候选人，再生成邀请计划。" if ids else "核对筛选范围，勿放宽联系方式要求。",
                         None if ids else "no_match")]
    if tool == "plan_invite_batch":
        if not isinstance(result, list) or len(result) != len(params["creatorIds"]):
            raise ValueError("plan_size_mismatch")
        decisions = []
        for i, (cid, row) in enumerate(zip(params["creatorIds"], result), 1):
            key = f"{ref}/{params['projectId']}/{i}/{cid}"
            if not isinstance(row, dict) or not {"creatorId", "status", "reason"} <= row.keys():
                code = "missing_field"
            elif row["creatorId"] != cid:
                code = "plan_id_mismatch"
            else:
                decisions.append(invite_decision(key, row, tool))
                continue
            errors.append(f"{key}\t{code}")
            decisions.append(decision(key, "contract", INFO, code, "核对本行标识与回包字段后重查。", code, 0))
        return decisions
    key = f"{ref}/{params['threadId']}"
    amounts = [str(item["amountMinor"]) for item in params["negotiationItems"]]
    count = integer(result["count"])
    fact = f"议价项 {len(amounts)} / 交付项 {count}"
    if result["aligned"] is not True or len(amounts) != count:
        return [decision(key, tool, INFO, fact, "按交付顺序逐项补齐或删减后再起草。", "item_mismatch")]
    currency = result["currency"]
    if not re.fullmatch("[A-Z]{3}", currency):
        raise ValueError("invalid_currency")
    draft = f"草稿：按交付顺序拟出价 {'、'.join(amounts)}（{currency} 最小货币单位）。请人工核价，未提交。"
    return [decision(key, tool, REVIEW, fact, draft, "human_confirmation")]


def http_decision(ref, exc):
    code = exc.code
    if code == 429:
        delay = str((exc.headers or {}).get("Retry-After", ""))
        wait = f"{delay} 秒" if re.fullmatch("[0-9]{1,9}", delay) else "服务端指定的时限"
        return decision(ref, "gateway", COST, f"HTTP 429 · 等待 {wait}",
                        "调用方遵守 Retry-After 后有限重试，禁止绕过配额。", "rate_limit")
    if code == 401:
        return decision(ref, "gateway", REVIEW, "HTTP 401", "请本人在平台重新认证，暂停自动重试。", "unauthenticated")
    if code == 403:
        return decision(ref, "gateway", DENY, "HTTP 403", "停止调用，请管理员核对品牌和资源归属。", "forbidden")
    return decision(ref, "gateway", REVIEW, "请求未获可用回执", "人工核对服务状态，勿推断结果。", "upstream_error", 0)


def run(data, call_tool=None):
    """Isolate fixture rows. Return structured decisions plus sanitized error codes."""
    decisions, errors, creators = [], [], []
    snapshot = {"creators": creators, "projects": data["projects"], "threads": data["threads"]}
    for section in ("creators", "requests", "inviteResults"):
        for index, raw in enumerate(data[section], 1):
            ref = f"{section}[{index}]"
            try:
                row = json.loads(raw) if isinstance(raw, str) else raw
                if not isinstance(row, dict):
                    raise ValueError("invalid_object")
                if section == "creators":
                    identifier(row["creatorId"])
                    integer(row["followers"])
                    integer(row["avgViews"])
                    if type(row["hasContact"]) is not bool or not all(
                        isinstance(row[k], str) and row[k].strip() for k in ("name", "platform")
                    ):
                        raise ValueError("invalid_creator")
                    creators.append(row)
                elif section == "requests":
                    ref = identifier(row["id"])
                    transport = call_tool or fixture_tool(snapshot, row.get("mockHttp"))
                    decisions.extend(evaluate_job(ref, row, transport, errors))
                else:
                    ref = "/".join(identifier(row[k]) for k in ("rowId", "projectId", "creatorId"))
                    decisions.append(invite_decision(ref, row, section))
                continue
            except HTTPError as exc:
                code = f"http_{exc.code}" if exc.code in (429, 401, 403) else "http_error"
                failure = http_decision(ref, exc)
            except Forbidden:
                code = "forbidden_parameter"
                failure = decision(ref, "contract", DENY, "工具或参数不在白名单",
                                   "移除越权字段，仅用授权对象标识生成计划或草稿。", code)
            except (KeyError, TypeError, ValueError, OSError) as exc:
                if isinstance(exc, json.JSONDecodeError):
                    code = "invalid_json"
                elif isinstance(exc, KeyError):
                    code = "missing_field"
                elif isinstance(exc, OSError):
                    code = "transport_error"
                else:
                    code = "invalid_data"
                failure = decision(ref, "contract", INFO if code != "transport_error" else REVIEW,
                                   code, "核对输入或回执，修复后仅重查本条。", code, 0)
            errors.append(f"{ref}\t{code}")
            decisions.append(failure)
    return decisions, errors


def render(decisions):
    lines = ["# 达人合作核对单", "", "按下一步分组。计划、入队、送达分别核对。邀请计划的行号从 1 开始。"]
    for category in CATEGORIES:
        group = [d for d in decisions if d["category"] == category]
        lines.extend(["", f"## {category}（{len(group)}）", ""])
        if not group:
            lines.append("无")
            continue
        lines.extend(["| 对象标识 | 分类 | 证据 | 建议下一步 |", "| --- | --- | --- | --- |"])
        for d in group:
            ev = d["evidence"][0]
            lines.append(f"| {ev['ref']} | {category} | {ev['source']} · {ev['fact']} | {d['recommended_next_action']} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=HERE / "fixtures" / "fixtures.json")
    parser.add_argument("--out-dir", type=Path, help="write only to this directory instead of both submission locations")
    args = parser.parse_args()
    try:
        data = json.loads(args.fixtures.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or any(not isinstance(data[k], list) for k in ("creators", "requests", "inviteResults")):
            raise ValueError("invalid_snapshot")
        decisions, errors = run(data)
        exit_code = 0
    except (OSError, KeyError, ValueError) as exc:
        if isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)):
            code = "invalid_json"
        else:
            code = "missing_field" if isinstance(exc, KeyError) else "invalid_snapshot"
        decisions = [decision("fixtures", "contract", INFO, code, "请检查文件路径、编码和顶层数据。", code, 0)]
        errors, exit_code = ["fixtures\t" + code], 2
    report = render(decisions)
    log = "".join(line + "\n" for line in errors)
    for directory in ([args.out_dir] if args.out_dir else [HERE, HERE.parent]):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "report.md").write_bytes(report.encode("utf-8"))
        (directory / "errors.log").write_bytes(log.encode("utf-8"))
    print(f"report.md: {len(decisions)} decisions | errors.log: {len(errors)} errors")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
