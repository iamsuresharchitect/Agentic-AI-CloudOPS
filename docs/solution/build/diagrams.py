"""Draw the solution diagrams (JPEG) and the per-hop video frames from one layout.

Usage:  python docs/solution/build/diagrams.py
Writes: docs/solution/architecture.jpg, docs/solution/packet-flow.jpg, docs/solution/build/frames/*.png
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
FRAMES = HERE / "frames"
FONTS = Path("C:/Windows/Fonts")

C = {
    "bg": "#f3f6f6", "surface": "#ffffff", "fg": "#142321", "muted": "#566a67", "line": "#c6d3d1",
    "zone": "#e8efee", "accent": "#0b7a71", "accent_soft": "#e3f3f1", "gate": "#b35a07", "gate_soft": "#fbefe2",
    "dim": "#cfd8d6", "dimtext": "#a3b0ad", "white": "#ffffff",
}


def font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont:
    name = "consola.ttf" if mono else ("segoeuib.ttf" if bold else "segoeui.ttf")
    return ImageFont.truetype(str(FONTS / name), size)


# ----------------------------------------------------------------------------------------------------------------------
# Packet-flow layout (logical 1200 x 620 space, scaled onto a 1920 x 1080 canvas)
# ----------------------------------------------------------------------------------------------------------------------
W, H, S, OX, OY = 1920, 1080, 1.5, 60, 92


def P(x: float, y: float) -> tuple[float, float]:
    return OX + x * S, OY + y * S


BOXES = {  # key: (x, y, w, h, title, subtitle, kind)
    "caller": (36, 64, 192, 48, "Caller", "\u201cbilling website is down\u201d", "box"),
    "incident": (36, 136, 192, 52, "Incident", "Category \u00b7 Application \u00b7 Environment", "box"),
    "br": (36, 220, 192, 52, "Business Rule + Script Include", "signs each event (HMAC-SHA256)", "box"),
    "pfix": (36, 318, 192, 60, "Proposed fix record", "Approve fix \u00b7 Reject fix buttons", "gate"),
    "eng": (36, 420, 192, 52, "TechOPS engineer", "member of the approver group", "box"),
    "waf": (288, 200, 128, 118, "AWS WAF", "ServiceNow IP only", "edge"),
    "intake": (440, 150, 124, 44, "intake \u03bb", "verify HMAC", "box"),
    "appr": (440, 330, 124, 44, "approval \u03bb", "HMAC \u00b7 group \u00b7 hash", "box"),
    "bedrock": (440, 64, 124, 48, "Amazon Bedrock", "Nova Pro \u00b7 Converse", "acc"),
    "inv": (608, 104, 230, 52, "Investigate \u03bb", "health sweep \u2192 Nova \u2192 findings", "acc"),
    "req": (608, 196, 230, 52, "Request approval", "waits for TechOPS (up to 4 h)", "gate"),
    "exe": (608, 288, 230, 52, "Execute \u03bb \u00b7 executor role", "kill switch \u00b7 tag \u00b7 precheck \u00b7 verify", "acc"),
    "close": (608, 386, 160, 52, "Close out \u03bb", "resolve or hand over", "box"),
    "secrets": (288, 548, 124, 40, "Secrets Manager", "", "box"),
    "ddb": (424, 548, 124, 40, "DynamoDB state", "", "box"),
    "s3": (560, 548, 140, 40, "S3 transcripts", "", "box"),
    "kill": (716, 548, 140, 40, "SSM kill switch", "", "box"),
    "ro": (912, 88, 256, 48, "CloudOpsAgentReadOnly", "read APIs + CloudOps-Diag-* only", "box"),
    "res": (912, 196, 256, 176, "Your resources", "", "res"),
    "fix": (912, 416, 256, 52, "CloudOpsAgentFix", "executor only \u00b7 cloudops:managed=true", "acc"),
}
ZONES = [  # (x, y, w, h, label)
    (16, 24, 232, 470, "SERVICENOW"),
    (268, 24, 604, 576, "AWS AGENT ACCOUNT · MUMBAI (ap-south-1)"),
    (892, 24, 292, 470, "TARGET ACCOUNT(S), 4 REGIONS"),
]
INTERNAL = [  # (points, label, label_pos)
    ([(132, 188), (132, 218)], "", None),
    ([(723, 156), (723, 194)], "fix proposed", (731, 180)),
    ([(723, 248), (723, 286)], "approved", (731, 272)),
    ([(688, 340), (688, 384)], "", None),
    ([(790, 340), (790, 546)], "checks", (798, 480)),
    ([(1040, 136), (1040, 194)], "describe \u00b7 metrics \u00b7 SSM", (1048, 170)),
]
LANE = [(592, 440), (258, 440), (258, 370), (230, 370)]
HOPS = {  # n: (segments, kind, boxes, badge positions)
    1: ([[(132, 112), (132, 134)]], "acc", ["caller", "incident"], [(152, 123)]),
    2: ([[(228, 246), (286, 232)]], "acc", ["br", "waf"], [(257, 226)]),
    3: ([[(416, 226), (438, 176)]], "acc", ["waf", "intake"], [(420, 190)]),
    4: ([[(564, 170), (606, 134)]], "acc", ["intake", "inv"], [(580, 166)]),
    5: ([[(838, 128), (910, 112)]], "acc", ["inv", "ro", "res"], [(874, 108)]),
    6: ([[(606, 116), (566, 94)]], "acc2", ["inv", "bedrock"], [(586, 94)]),
    7: ([LANE], "acc", ["inv", "req", "pfix"], [(420, 440)]),
    8: ([[(132, 420), (132, 380)]], "gate", ["eng", "pfix"], [(152, 399)]),
    9: ([[(228, 334), (286, 300)], [(416, 300), (438, 346)]], "gate", ["pfix", "waf", "appr"], [(257, 317)]),
    10: ([[(564, 346), (606, 230)]], "gate", ["appr", "req"], [(592, 270)]),
    11: ([[(838, 316), (910, 438)], [(1040, 416), (1040, 374)], [(790, 340), (790, 546)]], "acc",
         ["exe", "kill", "fix", "res"], [(874, 377)]),
    12: ([LANE], "acc", ["close", "pfix"], [(500, 440)]),
}
CAPTIONS = {
    1: "A caller raises an incident: Category Infrastructure, Application and Environment",
    2: "The Business Rule signs the event (HMAC) and posts it to /intake over HTTPS",
    3: "WAF admits only ServiceNow's IP; intake verifies the signature and re-reads the ticket",
    4: "Intake starts one Step Functions run per incident and assigns the ticket to the agent",
    5: "Investigate assumes the read-only role, searches all 4 regions, runs the health sweep",
    6: "Amazon Nova reasons over the evidence, reads a playbook and submits structured findings",
    7: "Findings and a proposed fix are written to ServiceNow; the workflow waits for approval",
    8: "A TechOPS engineer reviews the proposal and clicks Approve fix",
    9: "The approval is signed and sent to /approval; group, proposal and hash are checked",
    10: "The approval resumes the workflow, carrying the exact action hash that was approved",
    11: "Execute checks the kill switch and opt-in tag, assumes the fix role, acts once, verifies",
    12: "Close out resolves the ticket with what was done, or hands it to TechOPS with the reason",
}


def _box(d: ImageDraw.ImageDraw, key: str, emph: bool, dim: bool) -> None:
    x, y, w, h, title, sub, kind = BOXES[key]
    x0, y0 = P(x, y)
    x1, y1 = P(x + w, y + h)
    fill, edge, width = C["surface"], C["line"], 2
    if kind in ("acc",):
        edge, width = C["accent"], 3
    if kind == "gate":
        fill, edge, width = C["gate_soft"], C["gate"], 3
    if emph:
        width = 6
        edge = C["gate"] if kind == "gate" else C["accent"]
        fill = C["gate_soft"] if kind == "gate" else C["accent_soft"]
    if dim and not emph:
        edge = C["dim"]
    d.rounded_rectangle([x0, y0, x1, y1], radius=12, fill=fill, outline=edge, width=width)
    tcol = C["dimtext"] if dim and not emph else C["fg"]
    scol = C["dimtext"] if dim and not emph else C["muted"]
    if kind == "edge":
        d.text((x0 + 18, y0 + 14), "AWS WAF", font=font(20, True), fill=tcol)
        d.text((x0 + 18, y0 + 42), "ServiceNow IP only", font=font(16), fill=scol)
        d.line([x0 + 16, y0 + 78, x1 - 16, y0 + 78], fill=C["line"], width=2)
        d.text((x0 + 18, y0 + 90), "API Gateway", font=font(20, True), fill=tcol)
        d.text((x0 + 18, y0 + 120), "/intake", font=font(16, mono=True), fill=scol)
        d.text((x0 + 18, y0 + 142), "/approval", font=font(16, mono=True), fill=scol)
        return
    if kind == "res":
        d.text((x0 + 18, y0 + 14), title, font=font(20, True), fill=tcol)
        for i, line in enumerate(["EC2 + SSM agent (Linux, Windows)", "ECS services", "RDS databases",
                                  "Lambda functions", "CloudWatch \u00b7 CloudTrail",
                                  "fixes need tag cloudops:managed=true"]):
            d.text((x0 + 18, y0 + 50 + i * 30), line, font=font(16, bold=(i == 5)), fill=scol)
        return
    ty = y0 + (10 if sub else (y1 - y0 - 24) / 2)
    d.text((x0 + 16, ty), title, font=font(19, True), fill=tcol)
    if sub:
        d.text((x0 + 16, ty + 28), sub, font=font(15), fill=scol)


def _head(d, a, b, color, size=16):
    ang = math.atan2(b[1] - a[1], b[0] - a[0])
    p1 = (b[0] - size * math.cos(ang - 0.42), b[1] - size * math.sin(ang - 0.42))
    p2 = (b[0] - size * math.cos(ang + 0.42), b[1] - size * math.sin(ang + 0.42))
    d.polygon([b, p1, p2], fill=color)


def _line(d, pts, color, width, dashed=False, heads=("end",)):
    sp = [P(*p) for p in pts]
    for a, b in zip(sp, sp[1:]):
        if dashed:
            length = math.dist(a, b)
            n = max(1, int(length // 18))
            for i in range(n):
                if i % 2 == 0:
                    t0, t1 = i / n, min(1, (i + 1) / n)
                    d.line([a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0,
                            a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1], fill=color, width=width)
        else:
            d.line([a, b], fill=color, width=width)
    if "end" in heads:
        _head(d, sp[-2], sp[-1], color, 12 + width * 2)
    if "start" in heads:
        _head(d, sp[1], sp[0], color, 12 + width * 2)


def _badge(d, n, xy, color, r=16):
    x, y = P(*xy)
    d.ellipse([x - r, y - r, x + r, y + r], fill=color)
    f = font(17, True)
    t = str(n)
    tw = d.textlength(t, font=f)
    d.text((x - tw / 2, y - 12), t, font=f, fill=C["white"])


def packet_flow(highlight: int | None = None) -> Image.Image:
    img = Image.new("RGB", (W, H), C["bg"])
    d = ImageDraw.Draw(img)
    d.text((60, 22), "CloudOps Agent \u2014 packet flow", font=font(34, True), fill=C["fg"])
    d.text((60, 64), "ServiceNow incident \u2192 investigation \u2192 TechOPS approval \u2192 verified AWS fix",
           font=font(18), fill=C["muted"])
    for x, y, w, h, label in ZONES:
        x0, y0 = P(x, y)
        x1, y1 = P(x + w, y + h)
        d.rounded_rectangle([x0, y0, x1, y1], radius=14, fill=C["zone"], outline=C["line"], width=2)
        d.text((x0 + 22, y0 + 14), label, font=font(15, True), fill=C["muted"])
    sx0, sy0 = P(592, 70)
    sx1, sy1 = P(854, 454)
    d.rounded_rectangle([sx0, sy0, sx1, sy1], radius=14, outline=C["accent"], width=2)
    d.text((sx0 + 20, sy0 + 12), "STEP FUNCTIONS \u00b7 ONE RUN PER INCIDENT", font=font(14, True), fill=C["accent"])
    x0, y0 = P(288, 532)
    d.text((x0, y0 - 6), "SHARED STATE", font=font(14, True), fill=C["muted"])

    dim = highlight is not None
    emph_boxes = set(HOPS[highlight][2]) if highlight else set()
    for pts, label, lp in INTERNAL:
        _line(d, pts, C["dim"] if dim else C["fg"], 2)
        if label and lp:
            d.text(P(*lp), label, font=font(14), fill=C["dimtext"] if dim else C["muted"])
    for n, (segs, kind, _boxes, badges) in HOPS.items():
        if highlight == n:
            continue
        col = C["dim"] if dim else (C["gate"] if kind == "gate" else C["accent"])
        for seg in segs:
            _line(d, seg, col, 3, dashed=(kind == "gate"), heads=("end", "start") if kind == "acc2" else ("end",))
    if not dim:
        lx, ly = P(300, 452)
        d.text((lx, ly), "findings \u00b7 proposed fix \u00b7 notes \u00b7 resolve (OAuth, Table API)", font=font(15),
               fill=C["muted"])
    for key in BOXES:
        _box(d, key, key in emph_boxes, dim)
    if highlight:
        segs, kind, _b, _p = HOPS[highlight]
        col = C["gate"] if kind == "gate" else C["accent"]
        for seg in segs:
            _line(d, seg, col, 7, dashed=False, heads=("end", "start") if kind == "acc2" else ("end",))
    for n, (_s, kind, _b, badges) in HOPS.items():
        col = C["gate"] if kind == "gate" else C["accent"]
        if dim and n != highlight:
            col = C["dim"]
        for b in badges:
            _badge(d, n, b, col, r=22 if n == highlight else 16)
    if highlight:
        d.rectangle([0, H - 86, W, H], fill=C["fg"])
        d.text((60, H - 66), f"Step {highlight} of 12", font=font(20, True), fill="#7fd6cc")
        d.text((230, H - 68), CAPTIONS[highlight], font=font(26), fill=C["white"])
    else:
        d.text((60, H - 56), "Teal: agent path \u00b7 Amber dashed: human approval path \u00b7 numbers follow the order "
               "of a real incident", font=font(17), fill=C["muted"])
    return img


# ----------------------------------------------------------------------------------------------------------------------
# Architecture (layered component view)
# ----------------------------------------------------------------------------------------------------------------------
def _panel(d, x0, y0, x1, y1, title, lines, edge=None, fill=None, title_col=None):
    d.rounded_rectangle([x0, y0, x1, y1], radius=12, fill=fill or C["surface"], outline=edge or C["line"], width=2)
    d.text((x0 + 18, y0 + 12), title, font=font(19, True), fill=title_col or C["fg"])
    for i, line in enumerate(lines):
        d.text((x0 + 20, y0 + 46 + i * 27), "\u2022 " + line, font=font(16), fill=C["muted"])


def _arrow(d, a, b, color, label="", lpos=None, both=False, width=4):
    d.line([a, b], fill=color, width=width)
    _head(d, a, b, color, 20)
    if both:
        _head(d, b, a, color, 20)
    if label:
        f = font(16, True)
        tw = d.textlength(label, font=f)
        x, y = lpos or ((a[0] + b[0]) / 2 - tw / 2, (a[1] + b[1]) / 2 - 26)
        d.rectangle([x - 6, y - 2, x + tw + 6, y + 22], fill=C["bg"])
        d.text((x, y), label, font=f, fill=color)


def architecture() -> Image.Image:
    img = Image.new("RGB", (W, H), C["bg"])
    d = ImageDraw.Draw(img)
    d.text((60, 22), "CloudOps Agent \u2014 solution architecture", font=font(34, True), fill=C["fg"])
    d.text((60, 64), "One governed agent: ServiceNow intake, Amazon Nova on Bedrock, TechOPS approval, "
                     "deterministic execution", font=font(18), fill=C["muted"])
    # zones
    zones = [(40, 110, 470, 1010, "SERVICENOW"), (510, 110, 1400, 1010, "AWS AGENT ACCOUNT (home region ap-south-1, Mumbai)"),
             (1440, 110, 1880, 1010, "TARGET ACCOUNT(S) · 4 REGIONS")]
    for x0, y0, x1, y1, label in zones:
        d.rounded_rectangle([x0, y0, x1, y1], radius=16, fill=C["zone"], outline=C["line"], width=2)
        d.text((x0 + 22, y0 + 14), label, font=font(16, True), fill=C["muted"])
    # ServiceNow
    _panel(d, 64, 150, 446, 330, "Incident (Infrastructure)", ["Category, Application, Environment",
                                                               "Caller / TechOPS assignment", "Work notes, comments"])
    _panel(d, 64, 350, 446, 530, "Business Rule + Script Include", ["Signs events (HMAC-SHA256)",
                                                                     "POST /intake (async)", "Sync POST /approval"])
    _panel(d, 64, 550, 446, 730, "Approve fix / Reject fix", ["UI Actions, TechOPS group only",
                                                              "u_cloudops_proposed_fix table", "Action hash per proposal"],
           edge=C["gate"], fill=C["gate_soft"])
    _panel(d, 64, 750, 446, 990, "Agent identity", ["User cloudops.agent (integration)",
                                                    "OAuth client-credentials grant", "Scope useraccount",
                                                    "Roles itil, proposed-fix table"])
    # Agent account
    _panel(d, 534, 150, 950, 330, "Edge", ["AWS WAF: ServiceNow egress IP only", "API Gateway (REST, v1)",
                                           "/intake  \u00b7  /approval"])
    _panel(d, 970, 150, 1376, 330, "AI reasoning", ["Amazon Bedrock Converse API", "Nova Pro (APAC inference profile)",
                                                    "Tool use, forced final submit"], edge=C["accent"])
    _panel(d, 534, 350, 950, 640, "Orchestration + compute", ["Step Functions: one run per incident",
                                                              "9 Lambda functions (Python 3.12)",
                                                              "intake \u00b7 investigate \u00b7 ask caller",
                                                              "request approval \u00b7 approval callback",
                                                              "execute (executor role) \u00b7 close out",
                                                              "mark expired \u00b7 execution failed",
                                                              "EventBridge: failed runs \u2192 hand over"],
           edge=C["accent"])
    _panel(d, 970, 350, 1376, 640, "State and secrets", ["DynamoDB: workflow state, rate limits",
                                                         "S3: investigation transcripts (90 d)",
                                                         "Secrets Manager: OAuth client, HMAC key",
                                                         "SSM Parameter: kill switch",
                                                         "Playbooks + action catalogue (in code)"])
    _panel(d, 534, 660, 950, 880, "Observability", ["CloudWatch alarms (4) \u2192 SNS email",
                                                    "Dashboard cloudops-agent",
                                                    "Logs /cloudops/lambda/* (30 days)",
                                                    "Health sweep + transcripts per ticket"])
    _panel(d, 970, 660, 1376, 880, "Delivery", ["Terraform: bootstrap, agent, target, drill",
                                                "State in S3 (versioned, native locking)",
                                                "Lambda bundle built from src/ (manylinux)",
                                                "AWS CloudShell or Windows PowerShell"])
    d.rounded_rectangle([534, 900, 1376, 990], radius=12, fill=C["accent_soft"], outline=C["accent"], width=2)
    d.text((556, 912), "Safety layers", font=font(19, True), fill=C["accent"])
    d.text((720, 914), "AI has no write access \u00b7 approval bound to action hash \u00b7 opt-in tag cloudops:managed",
           font=font(16), fill=C["fg"])
    d.text((720, 946), "kill switch \u00b7 rate limit 3/resource/day \u00b7 live precheck \u00b7 verify after every fix",
           font=font(16), fill=C["fg"])
    # Target account
    _panel(d, 1464, 150, 1856, 325, "IAM roles (global)", ["CloudOpsAgentReadOnly (agent, executor)",
                                                           "CloudOpsAgentFix (executor only)",
                                                           "Fix writes need tag", "cloudops:managed=true"])
    _panel(d, 1464, 340, 1856, 475, "SSM documents (per region)", ["CloudOps-Diag-* (read-only)",
                                                                   "CloudOps-Fix-* (restart, cleanup, grow)",
                                                                   "Deployed in every managed region"])
    _panel(d, 1464, 490, 1856, 665, "Resources", ["EC2 Linux / Windows (SSM)", "ECS services, RDS, Lambda",
                                                  "Tags: Application, Environment",
                                                  "Evidence: CloudWatch, CloudTrail"])
    _panel(d, 1464, 680, 1856, 990, "Managed regions", ["ap-south-1  Mumbai (home region)",
                                                        "ap-southeast-1  Singapore",
                                                        "us-east-1  N. Virginia",
                                                        "eu-central-1  Frankfurt",
                                                        "Listed in settings.json \"regions\"",
                                                        "Each incident searches all four",
                                                        "Nova stays in Asia-Pacific (APAC)"], edge=C["accent"])
    # connectors
    _arrow(d, (446, 440), (534, 240), C["accent"], "signed HTTPS", (360, 300))
    _arrow(d, (534, 520), (446, 640), C["gate"], "OAuth Table API", (380, 735 - 160))
    _arrow(d, (1376, 500), (1464, 260), C["accent"], "STS AssumeRole", (1300, 370))
    d.text((60, H - 56), "Arrows: event and approval flow (teal), agent writes to ServiceNow (amber), "
                         "cross-account role assumption (teal).", font=font(17), fill=C["muted"])
    return img


def main() -> None:
    FRAMES.mkdir(parents=True, exist_ok=True)
    architecture().save(OUT / "architecture.jpg", quality=92)
    pf = packet_flow()
    pf.save(OUT / "packet-flow.jpg", quality=92)
    pf.save(FRAMES / "00-overview.png")
    for n in range(1, 13):
        packet_flow(n).save(FRAMES / f"{n:02d}.png")
    architecture().save(FRAMES / "99-architecture.png")
    (FRAMES / "captions.json").write_text(json.dumps(CAPTIONS, indent=2), encoding="utf-8")
    print("wrote", OUT / "architecture.jpg", OUT / "packet-flow.jpg", "and", len(list(FRAMES.glob("*.png"))), "frames")


if __name__ == "__main__":
    main()
