"""Recognize unavailable pages and keep challenge tokens out of citations."""
import re
from urllib.parse import urlsplit,urlunsplit,parse_qsl,urlencode

def clean_url(url):
    try:
        parts=urlsplit(url)
        query=[(k,v) for k,v in parse_qsl(parts.query,keep_blank_values=True) if not k.lower().startswith(('__cf','cf_chl'))]
        return urlunsplit((parts.scheme,parts.netloc,parts.path,urlencode(query),parts.fragment))
    except ValueError:return ''
def page_problem(url,title,text=''):
    if not url or url in ('about:blank','about:newtab'):
        return {'ok':False,'unavailable':True,'url':clean_url(url),'error':'No website has been opened in this isolated browser session. Do not treat the blank page as the requested website. Open the actual requested URL first, or ask which site the user means.'}
    title=(title or '').strip().casefold();content=(text or '').casefold()
    challenge=('__cf_chl' in url or 'cf_chl' in url or title in ('just a moment...','just a moment…','attention required! | cloudflare') or ('cloudflare' in content and any(s in content for s in ('verify you are human','checking your browser','enable javascript and cookies','performing security verification'))))
    if challenge:
        return {'ok':False,'blocked':True,'url':clean_url(url),'error':'A bot/security challenge blocked this page. No requested page facts were verified. Do not infer that the information is unavailable or unpublished. Do not solve/bypass the challenge; use another authoritative public source or ask the user to open the clean link.'}
    if (re.fullmatch(r'(?:sign in|log in|login)(?:\s*[|–—-].*)?',title) and any(x in content for x in ('password','email','username'))):
        return {'ok':False,'authentication_required':True,'url':clean_url(url),'error':'The current page is a sign-in screen, not the requested evidence. This does not establish that the whole site is private or that the requested facts are absent. Use authorized briefing/context or another accessible authoritative source. State which source supports the answer; do not invent account access.'}
    return None

def clean_error(text):
    return re.sub(r'https?://[^\s<>"\']+',lambda m:clean_url(m.group(0)),str(text))
