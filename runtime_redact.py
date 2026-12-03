"""Public runtime data never includes command arguments or URL credentials."""
import os
import re
from urllib.parse import urlsplit,urlunsplit

def safe_url(value):
    try:
        u=urlsplit(value)
        host=u.hostname or ''
        if ':' in host:host='['+host+']'
        if u.port:host+=':'+str(u.port)
        return urlunsplit((u.scheme,host,u.path,'',''))
    except (ValueError,TypeError):return 'URL скрыт'

def sanitized_error(exc):
    text=str(exc)
    for key,value in os.environ.items():
        if any(tag in key.upper() for tag in ('TOKEN','KEY','PASSWORD','SECRET')) and len(value)>=4:text=text.replace(value,'[скрыто]')
    return re.sub(r'https?://[^\s]+',lambda m:safe_url(m.group(0)),text)[:300]
