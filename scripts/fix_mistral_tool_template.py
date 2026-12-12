"""Create an Otto model alias with persistent tools; reuse downloaded weights.

Pass your Ollama HTTP address and base model explicitly. This never edits
Otto config or downloads model weights. Unknown templates are preserved.
"""
import argparse,hashlib,json,urllib.request
ORIGINAL='{{- range $index, $_ := .Messages }}\n{{- if eq .Role "system" }}[SYSTEM_PROMPT]{{ .Content }}[/SYSTEM_PROMPT]\n{{- else if eq .Role "user" }}\n{{- if and (le (len (slice $.Messages $index)) 2) $.Tools }}[AVAILABLE_TOOLS]{{ $.Tools }}[/AVAILABLE_TOOLS]\n{{- end }}[INST]{{ .Content }}[/INST]\n{{- else if eq .Role "assistant" }}\n{{- if .Content }}{{ .Content }}\n{{- if not (eq (len (slice $.Messages $index)) 1) }}</s>\n{{- end }}\n{{- else if .ToolCalls }}\n{{- range $i, $_ := .ToolCalls }}[TOOL_CALLS]{{ .Function.Name }}[CALL_ID]{{ $i }}[ARGS]{{ .Function.Arguments }}\n{{- end }}</s>\n{{- end }}\n{{- else if eq .Role "tool" }}[TOOL_RESULTS]{"content": {{ .Content }}}[/TOOL_RESULTS]\n{{- end }}\n{{- end }}'
FIXED='{{- if .Tools }}[AVAILABLE_TOOLS]{{ .Tools }}[/AVAILABLE_TOOLS]{{- end }}\n{{- range $index, $_ := .Messages }}\n{{- if eq .Role "system" }}[SYSTEM_PROMPT]{{ .Content }}[/SYSTEM_PROMPT]\n{{- else if eq .Role "user" }}\n[INST]{{ .Content }}[/INST]\n{{- else if eq .Role "assistant" }}\n{{- if .Content }}{{ .Content }}\n{{- end }}\n{{- if .ToolCalls }}\n{{- range $i, $_ := .ToolCalls }}[TOOL_CALLS]{{ .Function.Name }}[CALL_ID]{{ $i }}[ARGS]{{ .Function.Arguments }}\n{{- end }}\n{{- end }}{{- if not (eq (len (slice $.Messages $index)) 1) }}</s>{{- end }}\n{{- else if eq .Role "tool" }}[TOOL_RESULTS]{"content": {{ .Content }}}[/TOOL_RESULTS]\n{{- end }}\n{{- end }}'
def request(base,path,payload):
    req=urllib.request.Request(base.rstrip('/')+path,data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
    return json.load(urllib.request.urlopen(req,timeout=180))
def create(base,model,alias,context=32768):
    actual=request(base,'/api/show',{'model':model})['template']
    if actual!=ORIGINAL:raise ValueError('Unrecognized template; inspect it before changing model behavior')
    return request(base,'/api/create',{'model':alias,'from':model,'template':FIXED,'parameters':{'num_ctx':context},'stream':False})
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--ollama',required=True);p.add_argument('--base-model',required=True);p.add_argument('--alias',default='otto-mistral-tools:20261210');a=p.parse_args()
    print(json.dumps(create(a.ollama,a.base_model,a.alias)))
