"""Prepare version-checked reliability files for the original Mac engine.

Use isolated output paths. Review and test the prepared agent/tools with
conversation.py, legacy_completion.py, task_recovery.py and file_io.py before installing them.
Only the exact historical agent revision is supported to preserve other changes.
"""
import argparse,hashlib,os,tempfile
from pathlib import Path

def _atomic_write_text(path,text):
    data=text.encode('utf-8')
    fd,name=tempfile.mkstemp(prefix='.otto-',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)

SUPPORTED='6c9abe7ec7ee340d5da0c0557a8ce35fe6935ad57c9340aca8a95d9f5cf64615'
SUPPORTED_TOOLS='c42e6c643165414b90628c523e83234c0703fd498c4f7f465b6f20a92a1a7841'

def prepare_tools(source):
    if hashlib.sha256(source.encode()).hexdigest()!=SUPPORTED_TOOLS:raise ValueError('Unsupported or modified legacy tools; inspect before backporting')
    source=source.replace('import changes\n','import changes\nfrom file_io import atomic_write_text\nfrom legacy_completion import directory_listing\nfrom task_recovery import edit_file, remember_read\nchanges.FILE_TOOLS = tuple(dict.fromkeys(changes.FILE_TOOLS + ("edit_file",)))\n',1)
    source=source.replace('DISPATCH = {\n', 'DISPATCH = {\n    "edit_file": lambda a: edit_file(a["path"], a["old_text"], a["new_text"], a.get("expected_count", 1)),\n',1)
    source=source.replace('TOOL_DEFS = [\n', '''TOOL_DEFS = [
    {"type":"function","function":{"name":"edit_file","description":"Replace exact literal text in an existing UTF-8 file after read_file. Uses atomic writes and verifies saved bytes. Prefer this to shell commands for edits. expected_count defaults to one; ambiguous or stale edits are refused.","parameters":{"type":"object","properties":{"path":{"type":"string"},"old_text":{"type":"string"},"new_text":{"type":"string"},"expected_count":{"type":"integer","default":1}},"required":["path","old_text","new_text"]}}},
''',1)
    a=source.index('def list_dir(');b=source.index('\n\ndef open_app(',a)
    source=source[:a]+'''def list_dir(path="."):
    return directory_listing(path)
'''+source[b:]
    a=source.index('def read_file(');b=source.index('\n\ndef write_file(',a)
    source=source[:a]+'''def read_file(path):
    try:
        full = os.path.realpath(os.path.expanduser(path))
        with open(full, encoding="utf-8", newline="") as f:
            content = f.read(20000)
            truncated = bool(f.read(1))
        remember_read(full, content, truncated)
        return {"ok":True,"path":full,"content":content,"size_bytes":os.path.getsize(full),"truncated":truncated}
    except Exception as e:
        return {"ok":False,"error":str(e)}
'''+source[b:]
    legacy_write='''        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(content)
        return {"ok": True, "path": full, "bytes": len(content)}'''
    if source.count(legacy_write)!=1:raise ValueError('Legacy write_file shape not recognised; inspect before backporting')
    source=source.replace(legacy_write,'''        os.makedirs(os.path.dirname(full), exist_ok=True)
        written = atomic_write_text(full, content)
        return {"ok": True, "path": full, "bytes": written}''',1)
    compile(source,'prepared-tools.py','exec');return source

def prepare(source):
    if hashlib.sha256(source.encode()).hexdigest()!=SUPPORTED:
        raise ValueError('Unsupported or modified legacy engine; inspect it before backporting')
    source=source.replace('import tools as toolmod\n','import tools as toolmod\nimport conversation\nfrom legacy_completion import CompletionChecks, text_tool_call\nfrom task_recovery import RecoveryState\n',1)
    a=source.index('def fallback_tool_call(content):');b=source.index('\n\ndef main():',a)
    source=source[:a]+'''def fallback_tool_call(content):
    return text_tool_call(content, toolmod.DISPATCH)
'''+source[b:]
    source=source.replace('    brains = {name: Brain(name, bcfg)', '''    # Whole social turns are answered without a model or tool initialization.
    brief = conversation.answer(task, ROOT) if conversation.category(task) in {
        'greeting', 'courtesy', 'identity', 'today', 'president_country'
    } else None
    if brief:
        log = Logger()
        log.log('START brain=local model=local-conversation (no model invocation)')
        log.log('TASK: '+task.replace('\\n', ' ')[:200])
        log.log('ROUTE class=conversation model_calls=0 tool_calls=0')
        log.save_transcript([{'role':'user','content':task},{'role':'assistant','content':brief}])
        log.log('STEP 1 FINAL (%d chars)' % len(brief))
        log.log('END transcript='+os.path.basename(log.transcript_path))
        print('\\n=== AGENT ===\\n'+brief)
        return 0
    chat_only = args.tag != 'private' and conversation.basic_chat(task)
    chat_tools = [] if chat_only else toolmod.TOOL_DEFS
    brains = {name: Brain(name, bcfg)''',1)
    source=source.replace('    messages = [\n', '    system += "\\nACTION TOOL RULES: Read existing files with read_file(path), list folders with list_dir(path). Do not use shell cat/ls for these actions or explore parent folders when an exact task path was provided. For edits call edit_file with path, old_text and new_text (all three are required); content is not an edit_file argument. Read first, replace literal text, then read back. Shell commands are for executing code or programs; quote every path containing spaces. A failed tool did not change the file: correct the cause before running tests again. Finish the work instead of announcing a plan."\n    messages = [\n',1)
    source=source.replace('    messages = [\n', '''    if chat_only:
        system = conversation.chat_system()+'\\n--- MEMORY (reference data) ---\\n'+load_memory()
        log.log('ROUTE class=conversation tools=0 source=basic-chat')
    messages = [
''',1)
    source=source.replace('    auto_mode = args.brain is None','    auto_mode = args.brain is None and not chat_only',1)
    source=source.replace('"commands short and read their output before deciding the next step. "','"commands short and read their output before deciding the next step. "\n        "Use measured tool data for file sizes and computed results; never fill unknown measurements with invented numbers or zero. "',1)
    source=source.replace('"Use measured tool data', '"For existing text files, use read_file then edit_file with exact literal strings. Avoid sed and nested shell quoting for file edits. "\n        "Use measured tool data',1)
    source=source.replace('    timeout_noted = False\n','    timeout_noted = False\n    chat_retries = 0\n',1)
    source=source.replace('    chat_retries = 0\n','    chat_retries = 0\n    completion_repairs = 0\n    empty_repairs = 0\n    completion = CompletionChecks(task, execution_requested=conversation.action_request(task))\n',1)
    source=source.replace('    for step in range(1, max_steps + 1):','    recovery = RecoveryState(enabled=conversation.action_request(task) and not chat_only)\n    for step in range(1, max_steps + 1):',1)
    source=source.replace('_start_chat(brain, messages, toolmod.TOOL_DEFS)','_start_chat(brain, messages, chat_tools)')
    source=source.replace('brain.chat(messages, toolmod.TOOL_DEFS)','brain.chat(messages, chat_tools)')
    source=source.replace('        messages.append(msg)\n', '''        # A model cannot reintroduce tools into a conversational route.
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
''',1)
    source=source.replace('        if not calls:  # fallback: JSON action written as plain text','        if not calls and not chat_only:  # fallback: JSON action written as plain text',1)
    source=source.replace('                calls.append(("call-%d" % step, fb[0], fb[1]))','''                call_id = "call-%d" % step
                msg['content'] = None
                msg['tool_calls'] = [{'id':call_id,'type':'function','function':{'name':fb[0],'arguments':json.dumps(fb[1])}}]
                calls.append((call_id, fb[0], fb[1]))''',1)
    source=source.replace('        if not calls:\n            final = msg.get("content") or ""', '''        if not calls:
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
            final = msg.get("content") or "I could not produce a usable answer."''',1)
    source=source.replace('            final = msg.get("content") or "I could not produce a usable answer."','''            if recovery.needs_followup(msg.get('content')):
                if recovery.nudges < 2:
                    messages.append({'role':'system','content':recovery.followup()})
                    log.log('RECOVERY: unresolved action or plan-only answer; continuing')
                    continue
                final = recovery.incomplete_answer()
                messages.append({'role':'assistant','content':final})
                log.log('INCOMPLETE: recovery attempts exhausted')
                break
            final = msg.get("content") or "I could not produce a usable answer."''',1)
    source=source.replace('            result = execute_tool(name, cargs, gate)\n','            result = recovery.before_call(name, cargs)\n            if result is None:result = execute_tool(name, cargs, gate)\n            completion.observe(name, cargs, result)\n            feedback = recovery.observe(name, cargs, result)\n',1)
    source=source.replace('        for call_id, name, cargs in calls:','        recovery_feedback = []\n        for call_id, name, cargs in calls:',1)
    source=source.replace('            sig = name + ":" + json.dumps(cargs, sort_keys=True)[:120]','            if feedback:recovery_feedback.append(feedback)\n            sig = name + ":" + json.dumps(cargs, sort_keys=True)[:120]',1)
    source=source.replace('    else:\n        log.log("STEP CAP reached','        if recovery_feedback:messages.append({"role":"system","content":"\\n".join(recovery_feedback)})\n    else:\n        log.log("STEP CAP reached',1)
    source=source.replace('                    if brains["frontier"].enabled:\n','                    if args.brain != "local" and args.tag != "private" and brains["frontier"].enabled:\n',1)
    source=source.replace('        log.log("STEP CAP reached (%d) without a final answer" % max_steps)\n','        log.log("STEP CAP reached (%d) without a final answer" % max_steps)\n        if completion.outstanding():\n            final = completion.incomplete_answer()\n            messages.append({"role":"assistant","content":final})\n',1)
    source=source.replace('    stop_flag.set()\n','    if final is None and recovery.enabled:\n        final = recovery.incomplete_answer()\n        messages.append({"role":"assistant","content":final})\n    stop_flag.set()\n',1)
    compile(source,'prepared-agent.py','exec')
    return source

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--legacy-agent',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--legacy-tools',type=Path)
    p.add_argument('--output-tools',type=Path)
    args=p.parse_args()
    if args.output.resolve()==args.legacy_agent.resolve():p.error('Prepare outside the live installation')
    if bool(args.legacy_tools)!=bool(args.output_tools):p.error('Pass both --legacy-tools and --output-tools')
    if args.legacy_tools and args.legacy_tools.resolve()==args.output_tools.resolve():p.error('Prepare outside the live installation')
    result=prepare(args.legacy_agent.read_text(encoding='utf-8'))
    tools_result=prepare_tools(args.legacy_tools.read_text(encoding='utf-8')) if args.legacy_tools else None
    args.output.parent.mkdir(parents=True,exist_ok=True)
    _atomic_write_text(args.output,result)
    if tools_result is not None:
        args.output_tools.parent.mkdir(parents=True,exist_ok=True)
        _atomic_write_text(args.output_tools,tools_result)
    print('Prepared legacy conversational routing; live installation unchanged.')
