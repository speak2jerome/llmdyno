"""Keep Anthropic Messages requests acceptable to the model they go to. Standard library only: the run proxy imports
it inside its container, and llmdyno.llm imports it on the host.

Three things that agent harnesses written for older Claude models get wrong with the current ones:

* **Thinking budgets.** Claude Opus 4.7 and later, Sonnet 5 and later, Haiku 5 and later, and the Fable and Mythos
  models think adaptively: `thinking: {"type": "enabled", "budget_tokens": N}` is refused with a 400. Such a request
  is rewritten to `{"type": "adaptive"}`.
* **Effort.** Depth is set by `output_config.effort` instead, which harnesses don't write. The profile's reasoning
  effort is added there when the request has none.
* **Signed thinking in an edited history.** A thinking block's signature is bound to the conversation before it: the
  system prompt, the tools and the earlier turns. When a client changes any of those and replays the block, the API
  refuses the request. The documented recovery is to strip the thinking blocks and send the request once more; the
  stripped signatures are remembered, so the next turns don't fail on the same blocks.

`rewrite()` runs before a request goes out; `repair()` reads a 400 and fixes what it names, for one retry. What a
repair learns (this model refuses `disabled`, or `output_config`) is kept in the `learned` dict the caller holds for
its lifetime, so later requests are rewritten up front.
"""
import re

EFFORTS = ("low", "medium", "high", "xhigh", "max")
_CLAUDE = re.compile(r"claude-(opus|sonnet|haiku)-(\d{1,2})(?:-(\d{1,2}))?(?=-|$|@)")
# the first release of each line that only thinks adaptively (no thinking budgets)
_ADAPTIVE_FROM = {"opus": (4, 7), "sonnet": (5, 0), "haiku": (5, 0)}
_THINKING_TYPES = ("thinking", "redacted_thinking")


def thinks_adaptively(model):
    """From a model id alone: True when it only thinks adaptively, False when it takes a thinking budget, None when
    the id isn't a Claude model. Works with provider prefixes ("anthropic/claude-sonnet-5-5",
    "anthropic.claude-opus-5-5", "claude-opus-4-5@20251101")."""
    m = str(model or "").lower()
    if re.search(r"claude-(fable|mythos)", m):
        return True
    hit = _CLAUDE.search(m)
    if not hit:
        return False if "claude-" in m else None      # claude-3-5-sonnet and older namings take budgets
    major, minor = int(hit.group(2)), int(hit.group(3) or 0)
    return (major, minor) >= _ADAPTIVE_FROM[hit.group(1)]


def effort_for(reasoning):
    """A profile's reasoning effort as an Anthropic effort level, or None. "minimal" and "none" become "low": these
    models can't turn thinking off, and low effort is the closest."""
    r = str(reasoning or "").strip().lower()
    if not r:
        return None
    if r in ("minimal", "none", "off"):
        return "low"
    return r if r in EFFORTS else None


def strip_thinking(req, only=None):
    """Remove thinking and redacted_thinking blocks from the assistant turns (all, or those whose signature is in
    `only`); text and tool_use blocks stay. Returns the signatures removed."""
    removed = []
    for msg in req.get("messages") or []:
        content = msg.get("content")
        if msg.get("role") != "assistant" or not isinstance(content, list):
            continue
        kept = []
        for block in content:
            if isinstance(block, dict) and block.get("type") in _THINKING_TYPES:
                sig = block.get("signature") or block.get("data") or ""
                if only is None or sig in only:
                    removed.append(sig)
                    continue
            kept.append(block)
        if len(kept) != len(content):
            msg["content"] = kept or [{"type": "text", "text": ""}]
    return removed


def rewrite(req, adaptive, effort=None, learned=None, bad_signatures=None):
    """Fix a request before it is sent. `adaptive`: the model only thinks adaptively (True), takes budgets (False) or
    is unknown (None). Returns the list of changes made (empty when none)."""
    learned = learned if learned is not None else {}
    changes = []
    adaptive = adaptive or learned.get("adaptive")
    thinking = req.get("thinking")
    if adaptive and isinstance(thinking, dict) and thinking.get("type") == "enabled":
        new = {"type": "adaptive"}
        if thinking.get("display"):
            new["display"] = thinking["display"]
        req["thinking"] = new
        changes.append("thinking budget -> adaptive")
    if learned.get("no_disabled") and isinstance(req.get("thinking"), dict) and req["thinking"].get("type") == "disabled":
        req.pop("thinking")
        changes.append("thinking disabled -> default")
    level = effort_for(effort)
    if adaptive and level and not learned.get("no_effort"):
        oc = req.get("output_config")
        if not isinstance(oc, dict):
            oc = {}
        if "effort" not in oc:
            req["output_config"] = {**oc, "effort": level}
            learned.setdefault("effort_added", True)
            changes.append(f"effort {level}")
    if bad_signatures:
        gone = strip_thinking(req, only=bad_signatures)
        if gone:
            changes.append(f"{len(gone)} stale thinking block(s) removed")
    return changes


def repair(req, error_text, learned, bad_signatures, effort_added=False, effort=None):
    """Fix what a 400 from the Messages API names, for one retry. Returns a short description of the fix, or None
    when the error is not one of these (the caller then passes it on). `learned` and `bad_signatures` are updated so
    later requests are fixed before they are sent."""
    msg = str(error_text or "").lower()
    thinking = req.get("thinking") if isinstance(req.get("thinking"), dict) else {}
    if "signature" in msg and "thinking" in msg:
        gone = strip_thinking(req)
        if gone:
            bad_signatures.update(s for s in gone if s)
            return f"history edited: {len(gone)} thinking block(s) removed"
    if thinking.get("type") == "enabled" and ("thinking.type" in msg or "budget_tokens" in msg or "adaptive" in msg
                                               or ("thinking" in msg and "enabled" in msg)):
        learned["adaptive"] = True
        new = {"type": "adaptive"}
        if thinking.get("display"):
            new["display"] = thinking["display"]
        req["thinking"] = new
        level = effort_for(effort)
        oc = req.get("output_config") if isinstance(req.get("output_config"), dict) else {}
        if level and "effort" not in oc and not learned.get("no_effort"):
            req["output_config"] = {**oc, "effort": level}
            learned["effort_added"] = True
        return "thinking budget -> adaptive"
    if thinking.get("type") == "disabled" and "disabled" in msg:
        learned["no_disabled"] = True
        req.pop("thinking", None)
        return "thinking disabled -> default"
    oc = req.get("output_config")
    if effort_added and isinstance(oc, dict) and "effort" in oc and ("effort" in msg or "output_config" in msg):
        learned["no_effort"] = True
        oc.pop("effort", None)
        if not oc:
            req.pop("output_config", None)
        return "effort not accepted"
    return None
