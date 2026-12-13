"""Interruptible HTTP helper; credentials arrive on stdin, never argv or logs."""
import base64
import json
import sys
import urllib.error
import urllib.request

def main():
    c=json.load(sys.stdin)
    raw=base64.b64decode(c['raw']) if c.get('raw') is not None else None
    if c.get('payload') is not None:
        raw=json.dumps(c['payload']).encode()
        c['headers']['Content-Type']='application/json'
    request=urllib.request.Request(c['url'],data=raw,headers=c['headers'],method=c.get('method'))
    try:
        with urllib.request.urlopen(request,timeout=c['timeout']) as response:
            blob=response.read()
            result={'json':json.loads(blob)} if 'json' in response.headers.get('Content-Type','') else {'bytes':base64.b64encode(blob).decode()}
    except urllib.error.HTTPError as error:
        with error:result={'http_error':error.code}
    except (urllib.error.URLError,TimeoutError,OSError):
        result={'error':'Сервис недоступен. Проверьте адрес, запуск модели и соединение.'}
    print(json.dumps(result))

if __name__=='__main__':main()
