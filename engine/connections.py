"""Cheap local-transport checks. Never contacts an outside AI provider."""
import socket,json,urllib.request
from urllib.parse import urlsplit

def reachable(config,timeout=.6):
 try:
  url=urlsplit(config.get('base_url',''));port=url.port or (443 if url.scheme=='https' else 80)
  if not url.hostname:return False
  with socket.create_connection((url.hostname,port),timeout=timeout):return True
 except (OSError,ValueError):return False

def local_paths(config):
 primary=reachable(config);fallback=config.get('fallback')
 fallback_up=reachable(fallback) if isinstance(fallback,dict) else False
 warm=None
 if primary and fallback_up:
  try:
   endpoint=config['base_url'].rstrip('/').removesuffix('/v1')+'/api/ps'
   with urllib.request.urlopen(endpoint,timeout=.8) as response:data=json.load(response)
   warm=any(m.get('name')==config.get('model') or m.get('model')==config.get('model') for m in data.get('models',[]))
  except (OSError,ValueError,TypeError):pass
 return {'primary':primary,'fallback':fallback_up,'prefer_warm_fallback':primary and fallback_up and warm is False}
