"""Opt-in, approximate weather location. Never infer a city from IP or memory."""
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re


def load(root):
    try:
        value=json.loads((Path(root)/'location.json').read_text(encoding="utf-8"))
        if value.get('source')=='device':
            stamp=datetime.fromisoformat(value['captured_at'])
            if (datetime.now(timezone.utc)-stamp).total_seconds()>86400:
                return {'configured':False,'expired':True}
        return dict(value,configured=True)
    except (OSError,ValueError,TypeError,KeyError):
        return {'configured':False}


def save(root, body):
    path=Path(root)/'location.json'
    if body.get('clear'):
        path.unlink(missing_ok=True)
        return {'ok':True,'configured':False}
    city=str(body.get('city') or '').strip()
    if city:
        if len(city)>120 or any(not (c.isalnum() or c in " ,.'’-()") for c in city):
            raise ValueError('Enter a city and optional country.')
        value={'city':city,'source':'manual','captured_at':datetime.now(timezone.utc).isoformat()}
    elif body.get('consent') is True:
        lat,lon=body.get('latitude'),body.get('longitude')
        if isinstance(lat,bool) or isinstance(lon,bool) or not isinstance(lat,(float,int)) or not isinstance(lon,(float,int)) or not math.isfinite(lat) or not math.isfinite(lon) or not -90<=lat<=90 or not -180<=lon<=180:
            raise ValueError('Location was unavailable. Enter a city instead.')
        # Coarse values only: exact device coordinates are never persisted.
        value={'latitude':round(lat,2),'longitude':round(lon,2),'source':'device','captured_at':datetime.now(timezone.utc).isoformat()}
    else:
        raise ValueError('Choose a city or allow approximate location for weather.')
    tmp=path.with_suffix('.tmp');fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w', encoding="utf-8") as stream:json.dump(value,stream)
    os.replace(tmp,path)
    return {'ok':True,**load(root)}


def is_weather(task):
    return not re.search(r'\b(?:build|create|develop|debug|implement|design|write|fix|test)\b',task,re.I) and bool(re.search(r'\b(?:weather|forecast|temperature|rain|raining|sunny)\b',task,re.I))


def explicit_place(task):
    return bool(re.search(r'\b(?:in|for|near|around|at)\s+(?!(?:me|my|here|today|tomorrow|this|the weather)\b)[A-Za-zÀ-ž]',task,re.I))


def question_if_missing(task,root):
    if is_weather(task) and not explicit_place(task) and not load(root).get('configured'):
        return 'Which city should I use for the weather? You can also choose Use my location in Settings. I won’t guess your location.'
    return None


def prompt_context(task,root):
    if not is_weather(task) or explicit_place(task):return ''
    value=load(root)
    if not value.get('configured'):return ''
    label=value.get('city') or ('approximate coordinates '+str(value['latitude'])+', '+str(value['longitude']))
    return '\nWEATHER LOCATION: The user chose '+label+' ('+value['source']+', saved '+value['captured_at']+'). Use only for this weather request. Fetch current weather; name the location, source and observation/update time. A saved city is not a GPS fix. Never substitute a remembered city or an IP-derived location.\n'
