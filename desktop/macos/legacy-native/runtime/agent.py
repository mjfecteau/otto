#!/usr/bin/env python3
"""Matthew's two-brain personal agent -- the loop.

    python3 agent.py "check the GPU and write a status note"
    python3 agent.py --task tasks/msi_status.md
    python3 agent.py --tag hard "..."        # route to the frontier brain
    python3 agent.py --brain local "..."     # force a brain
    python3 agent.py --model some:model "..."  # override the brain's model

Routing (see README.md): routine/private tasks -> local brain; hard tasks
-> frontier brain if it is enabled (API key present), else local with a
note. If the local brain fails the same step twice and the frontier brain
is enabled, the run escalates to the frontier brain for the remaining
steps; if it is not enabled, the escalation is only noted in the log.

Auto mode (no --brain) adds a responsiveness guard: while a run is on
the local brain, every brain call gets auto_local_timeout_s seconds
(default 20) to answer; if it does not, the call is abandoned and the
run switches to the frontier brain for the remaining steps (Sol, or
Astra when hard-tagged). If the frontier brain is not enabled, the run
simply keeps waiting on the local call, as before. An explicit --brain
choice is never overridden by the guard.
"""
import argparse
import json
import os
import re
import sys
import threading
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from brains import Brain, BrainError
import approvals
import changes
import tools as toolmod
import conversation
from legacy_completion import CompletionChecks, text_tool_call
from task_recovery import RecoveryState
from session_context import load_context, effective_task, reserve_log, contextual_messages
from model_transport import user_error

ROOT = os.path.dirname(os.path.abspath(__file__))


def load_config():
    with open(os.path.join(ROOT, "config.json")) as f:
        return json.load(f)


def load_memory():
    path = os.path.join(ROOT, "memory", "MEMORY.md")
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return "(no memory file yet)"


class Logger:
    def __init__(self):
        os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
        self.stamp, path, self.f = reserve_log(os.path.join(ROOT, "logs"))
        self.log_path = str(path)
        self.transcript_path = os.path.join(ROOT, "logs", "transcript-" + self.stamp + ".json")

    def log(self, line):
        entry = "%s  %s" % (datetime.now().strftime("%H:%M:%S"), line)
        print(entry, flush=True)
        self.f.write(entry + "\n")
        self.f.flush()

    def save_transcript(self, messages):
        fd = os.open(self.transcript_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(messages, f, indent=1)


def pick_brain(cfg, brains, tag, override):
    """Return (brain_name, note). The router in one place."""
    if override:
        return override, "forced by --brain"
    if tag == "hard":
        if brains["frontier"].enabled:
            return "frontier", "tag=hard, frontier enabled"
        return "local", "tag=hard but frontier NOT enabled (no API key) -- staying local"
    return cfg.get("routing", {}).get("default", "local"), "tag=%s -> default" % tag


def _start_chat(brain, messages, tools):
    """Start brain.chat on a daemon thread; returns (thread, box).
    When the thread finishes, box holds "msg" or "err". Used by the
    Auto-mode responsiveness guard: if the thread outlives its deadline
    it is simply abandoned -- nobody ever reads its box again, so a
    late local-brain result can never leak into the transcript."""
    box = {}

    def _run():
        try:
            box["msg"] = brain.chat(messages, tools)
        except BaseException as e:  # re-raised by _finish_chat
            box["err"] = e

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t, box


def _finish_chat(t, box):
    """Wait for a _start_chat thread to end and return its message,
    re-raising whatever it captured (BrainError in practice) exactly
    as a direct brain.chat call would have raised it."""
    t.join()
    if "err" in box:
        raise box["err"]
    return box.get("msg")


def execute_tool(name, cargs, gate):
    """Run one tool call, with the brakes applied:
    denylist refusals pass straight through (they refuse themselves);
    consequential calls pause at the approval gate first."""
    if toolmod.would_deny(name, cargs):
        return toolmod.call_tool(name, cargs)
    if toolmod.needs_approval(name, cargs):
        summary = toolmod.describe_action(name, cargs)
        if gate.ask(name, cargs, summary):
            return toolmod.call_tool(name, cargs)
        return {
            "ok": False,
            "not_approved": True,
            "error": "Matthew did not approve this action, so it was NOT "
                     "done. Do not retry it. Carry on with the rest of "
                     "the task, or finish and note that it was skipped.",
        }
    return toolmod.call_tool(name, cargs)


def _tty_approver(run_id, stop_flag):
    """At a real terminal, let Matthew answer approval requests by
    typing. (Under the web GUI stdin is a pipe and this never starts;
    there the GUI's approval card writes the answer instead.)"""
    seen = set()
    while not stop_flag.is_set():
        for rec in approvals.list_pending():
            rid = rec.get("id", "")
            if rec.get("run") != run_id or rid in seen:
                continue
            seen.add(rid)
            print("\n>>> APPROVAL NEEDED: %s" % rec.get("summary", rid),
                  flush=True)
            try:
                typed = input("    Type 'approve' or 'deny': ").strip().lower()
            except EOFError:
                return
            approvals.answer(rid,
                             "approve" if typed.startswith("a") else "deny",
                             via="tty")
        stop_flag.wait(0.5)


def fallback_tool_call(content):
    return text_tool_call(content, toolmod.DISPATCH)


def main():
    ap = argparse.ArgumentParser(description="Two-brain personal agent")
    ap.add_argument("task", nargs="?", help="task text")
    ap.add_argument("--task", dest="task_file", help="read the task from a file")
    ap.add_argument("--tag", default="routine",
                    choices=["routine", "private", "hard"],
                    help="routine/private -> local; hard -> frontier if enabled")
    ap.add_argument("--brain", choices=["local", "frontier"], help="force a brain")
    ap.add_argument("--model", help="override the chosen brain's model")
    ap.add_argument("--max-steps", type=int, help="override the step cap")
    ap.add_argument("--parent-run", help="continue this selected saved chat")
    args = ap.parse_args()

    if args.task_file:
        with open(args.task_file) as f:
            task = f.read().strip()
    elif args.task:
        task = args.task
    else:
        ap.error("give a task as text or with --task FILE")

    os.chdir(ROOT)  # relative paths in tasks resolve inside the agent home
    cfg = load_config()
    try:prior = load_context(ROOT, args.parent_run)
    except ValueError as error:ap.error(str(error))
    requested_task = effective_task(task, prior)
    # Whole social turns are answered without a model or tool initialization.
    brief = conversation.answer(task, ROOT) if not prior and conversation.category(task) in {
        'greeting', 'courtesy', 'identity', 'today', 'president_country'
    } else None
    if brief:
        log = Logger()
        log.log('START brain=local model=local-conversation (no model invocation)')
        log.log('TASK: '+task.replace('\n', ' ')[:200])
        log.log('ROUTE class=conversation model_calls=0 tool_calls=0')
        log.save_transcript([{'role':'user','content':task},{'role':'assistant','content':brief}])
        log.log('STEP 1 FINAL (%d chars)' % len(brief))
        log.log('END transcript='+os.path.basename(log.transcript_path))
        print('\n=== AGENT ===\n'+brief)
        return 0
    chat_only = args.tag != 'private' and conversation.basic_chat(requested_task)
    chat_tools = [] if chat_only else toolmod.TOOL_DEFS
    brains = {name: Brain(name, bcfg) for name, bcfg in cfg["brains"].items()}
    if args.brain == "frontier" and not brains["frontier"].enabled:
        print("Frontier brain is not enabled (no API key in the environment).")
        print("See README.md: 'Adding the frontier brain later'.")
        return 2

    brain_name, why = pick_brain(cfg, brains, args.tag, args.brain)
    brain = brains[brain_name]
    if args.model:
        brain.model = args.model
    elif brain_name == "frontier" and args.tag == "hard" and brain.model_hard:
        # Hard tasks on the frontier brain use the hard model (Astra);
        # everyday frontier work uses the default model (Sol).
        brain.model = brain.model_hard
    max_steps = args.max_steps or cfg.get("max_steps", 25)

    log = Logger()
    for configured in brains.values():
        configured.on_retry = lambda attempt, detail: log.log("RECONNECT attempt=%d: %s" % (attempt, detail))
    changes.begin(log.stamp)  # record this run's file edits (changes.py)
    log.log("START brain=%s model=%s (%s)" % (brain_name, brain.model, why))
    log.log("TASK: %s" % task.replace("\n", " ")[:200])

    gate = approvals.Gate(
        run_id=log.stamp,
        timeout_secs=int(cfg.get("approval_timeout_secs", 180)),
        log=log.log,
    )
    stop_flag = threading.Event()
    if sys.stdin.isatty():
        threading.Thread(target=_tty_approver,
                         args=(log.stamp, stop_flag), daemon=True).start()

    system = (
        "You are Otto, Matthew's personal agent, running on %s.\n"
        "Today is %s. Work through the task using the tools. Keep shell "
        "commands short and read their output before deciding the next step. "
        "For existing text files, use read_file then edit_file with exact literal strings. Avoid sed and nested shell quoting for file edits. "
        "Use measured tool data for file sizes and computed results; never fill unknown measurements with invented numbers or zero. "
        "If the task asks for a file to be written, you MUST call write_file "
        "to actually create it before finishing -- describing the file in "
        "your reply does not count. "
        "If a later action depends on a tool's output, WAIT for that output "
        "before acting: do not issue dependent calls in the same step, and "
        "never put placeholder text where real results belong. "
        "Some actions -- sending a message, deleting a file -- pause for "
        "Matthew's approval in the interface before they happen. That pause "
        "is normal. If an action comes back not approved, do NOT retry it: "
        "note it in your summary and move on. "
        "When the task is fully done, stop calling tools and give a brief "
        "final summary.\n\n--- MEMORY ---\n%s"
        % (cfg.get("machine_label", "his computer"),
           datetime.now().strftime("%A %Y-%m-%d %H:%M"), load_memory())
    )
    system += "\nACTION TOOL RULES: Read existing files with read_file(path), list folders with list_dir(path). Do not use shell cat/ls for these actions or explore parent folders when an exact task path was provided. For edits call edit_file with path, old_text and new_text (all three are required); content is not an edit_file argument. Read first, replace literal text, then read back. Shell commands are for executing code or programs; quote every path containing spaces. A failed tool did not change the file: correct the cause before running tests again. Finish the work instead of announcing a plan."
    if chat_only:
        system = conversation.chat_system()+'\n--- MEMORY (reference data) ---\n'+load_memory()
        log.log('ROUTE class=conversation tools=0 source=basic-chat')
    messages = [{"role": "system", "content": system}] + prior + [{"role": "user", "content": task}]
    if prior:
        log.log("CONTEXT selected=%s messages=%d" % (args.parent_run, len(prior)))

    failures = {}       # signature -> consecutive failure count
    escalated = False
    final = None
    # Auto-mode responsiveness guard: active only when the router chose
    # the brain (no --brain) and the run is currently on the local
    # brain. Explicit --brain local/frontier runs are never guarded.
    auto_mode = args.brain is None and not chat_only and args.tag != 'private'
    try:
        auto_timeout = float(cfg.get("auto_local_timeout_s", 20))
    except (TypeError, ValueError):
        auto_timeout = 20.0
    if auto_timeout <= 0:
        auto_timeout = None  # knob at 0 disables the guard
    timeout_noted = False
    chat_retries = 0
    completion_repairs = 0
    empty_repairs = 0
    completion = CompletionChecks(requested_task, execution_requested=conversation.action_request(requested_task))
    recovery = RecoveryState(enabled=conversation.action_request(requested_task) and not chat_only)
    brain_failed = False
    for step in range(1, max_steps + 1):
        try:
            if auto_mode and brain_name == "local" and auto_timeout:
                t, box = _start_chat(brain, contextual_messages(messages, cfg, brain_name, brain.model), chat_tools)
                t.join(auto_timeout)
                if not t.is_alive():
                    msg = _finish_chat(t, box)
                elif brains["frontier"].enabled:
                    # Local brain did not answer in time: abandon the
                    # call (its late result is never read) and re-issue
                    # the same call on the frontier brain, which the run
                    # keeps for the remaining steps.
                    escalated = True
                    brain = brains["frontier"]
                    if args.model:
                        brain.model = args.model
                    elif args.tag == "hard" and brain.model_hard:
                        brain.model = brain.model_hard
                    brain_name = "frontier"
                    log.log("ESCALATION: local brain did not answer "
                            "within %gs -> switching to frontier (%s)"
                            % (auto_timeout, brain.model))
                    msg = brain.chat(contextual_messages(messages, cfg, brain_name, brain.model), chat_tools)
                else:
                    # No frontier to switch to: keep waiting on the
                    # local call, exactly as an unguarded run would.
                    if not timeout_noted:
                        timeout_noted = True
                        log.log("ESCALATION NOTED: local brain did not "
                                "answer within %gs; frontier not enabled, "
                                "staying local and waiting" % auto_timeout)
                    msg = _finish_chat(t, box)
            else:
                msg = brain.chat(contextual_messages(messages, cfg, brain_name, brain.model), chat_tools)
        except BrainError as e:
            log.log("STEP %d BRAIN ERROR: %s" % (step, e))
            brain_failed = True
            final = user_error(e)
            messages.append({"role":"assistant","content":final})
            break
        # A model cannot reintroduce tools into a conversational route.
        if chat_only and (msg.get('tool_calls') or fallback_tool_call(msg.get('content'))):
            log.log('BLOCKED unsolicited tool response on conversation route')
            chat_retries += 1
            if chat_retries > 1:
                final = 'I could not produce a usable answer. Please try asking again.'
                messages.append({'role':'assistant','content':final})
                break
            messages.append({'role':'system','content':'Answer the user directly in plain language. No tools or JSON actions are available or requested.'})
            continue
        messages.append(msg)

        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function", {})
            try:
                cargs = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                cargs = {}
            calls.append((tc.get("id", "call-%d" % step), fn.get("name", ""), cargs))
        if not calls and not chat_only:  # fallback: JSON action written as plain text
            fb = fallback_tool_call(msg.get("content"))
            if fb:
                call_id = "call-%d" % step
                msg['content'] = None
                msg['tool_calls'] = [{'id':call_id,'type':'function','function':{'name':fb[0],'arguments':json.dumps(fb[1])}}]
                calls.append((call_id, fb[0], fb[1]))

        if not calls:
            if completion.outstanding():
                if completion_repairs < 4:
                    completion_repairs += 1
                    messages.append({'role':'system','content':completion.repair_prompt()})
                    log.log('VERIFY: pending output readback or requested test receipt; continuing')
                    continue
                final = completion.incomplete_answer()
                messages.append({'role':'assistant','content':final})
                log.log('INCOMPLETE: '+completion.outstanding())
                break
            if not (msg.get('content') or '').strip() and empty_repairs < 1:
                empty_repairs += 1
                messages.append({'role':'system','content':'Your response was empty. Finish the requested work and provide a concise answer using only actual results.'})
                continue
            if recovery.needs_followup(msg.get('content')):
                if recovery.nudges < 2:
                    messages.append({'role':'system','content':recovery.followup()})
                    log.log('RECOVERY: unresolved action or plan-only answer; continuing')
                    continue
                final = recovery.incomplete_answer()
                messages.append({'role':'assistant','content':final})
                log.log('INCOMPLETE: recovery attempts exhausted')
                break
            final = msg.get("content") or "I could not produce a usable answer."
            log.log("STEP %d FINAL (%d chars)" % (step, len(final)))
            break

        recovery_feedback = []
        for call_id, name, cargs in calls:
            result = recovery.before_call(name, cargs)
            if result is None:result = execute_tool(name, cargs, gate)
            completion.observe(name, cargs, result)
            feedback = recovery.observe(name, cargs, result)
            blob = json.dumps(result)
            log.log("STEP %d TOOL %s args=%s -> %d bytes ok=%s"
                    % (step, name, json.dumps(cargs)[:160], len(blob),
                       result.get("ok")))
            messages.append({"role": "tool", "tool_call_id": call_id,
                             "content": blob[:9000]})
            if feedback:recovery_feedback.append(feedback)
            sig = name + ":" + json.dumps(cargs, sort_keys=True)[:120]
            if result.get("ok"):
                failures.pop(sig, None)
            else:
                failures[sig] = failures.get(sig, 0) + 1
                if failures[sig] >= 2 and brain_name == "local" and not escalated:
                    escalated = True
                    if args.brain != "local" and args.tag != "private" and brains["frontier"].enabled:
                        brain = brains["frontier"]
                        brain_name = "frontier"
                        log.log("ESCALATION: local failed '%s' twice -> "
                                "switching to frontier (%s)" % (sig, brain.model))
                    else:
                        log.log("ESCALATION NOTED: local failed '%s' twice; "
                                "frontier not enabled, staying local" % sig)
        if recovery_feedback:messages.append({"role":"system","content":"\n".join(recovery_feedback)})
    else:
        log.log("STEP CAP reached (%d) without a final answer" % max_steps)
        if completion.outstanding():
            final = completion.incomplete_answer()
            messages.append({"role":"assistant","content":final})

    if final is None and recovery.enabled:
        final = recovery.incomplete_answer()
        messages.append({"role":"assistant","content":final})
    stop_flag.set()
    log.save_transcript(messages)
    log.log("END transcript=%s" % os.path.basename(log.transcript_path))
    if final:
        print("\n=== AGENT ===\n" + final)
    return 1 if brain_failed else 0


if __name__ == "__main__":
    sys.exit(main())
