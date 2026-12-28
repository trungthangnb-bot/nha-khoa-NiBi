
"""Read-only NiBi Deck on the staff-only Wi-Fi; separate listener, no public tunnel."""
from pathlib import Path
import ipaddress,re,os
import httpx
from fastapi import FastAPI,HTTPException,Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse,JSONResponse,FileResponse,RedirectResponse,Response
from .desk_live import install_desk
from .main import db,load_patient_detail,current_user
BASE=Path(__file__).resolve().parent.parent
STATIC=BASE/'static'
LAN=ipaddress.ip_network('192.168.0.0/24')
HOST=os.getenv('NIBI_DECK_LAN_HOST','192.168.0.119:8443')
if HOST not in ('192.168.0.119:8443','nibi-deck.local:8765'): raise RuntimeError('Unexpected LAN Deck hostname')
ORIGIN='https://'+HOST
REMOTE='/admin?tab=patients'
ADMIN_POSTS=frozenset(('/api/auth/login','/api/auth/logout','/api/desk/open-ezdent','/api/desk/find-ezdent','/api/desk/create-ezdent','/api/desk/create-ezdent-direct','/api/desk/check-ezdent','/api/desk/check-ezdent-direct','/api/desk/open-ezdent-direct'))
NO_STORE={'Cache-Control':'no-store, private','Pragma':'no-cache','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer','X-Frame-Options':'DENY'}
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
app.add_middleware(GZipMiddleware,minimum_size=500)
def rejection(request):
    try: ip=ipaddress.ip_address(request.client.host)
    except (ValueError,AttributeError): return 'network'
    if ip not in LAN: return 'network'
    if request.url.scheme!='https': return 'https'
    if request.headers.get('host')!=HOST: return 'host'
    if any(k in request.headers for k in ('forwarded','x-forwarded-for','x-forwarded-host','x-forwarded-proto','cf-connecting-ip','cf-ray')): return 'forwarded'
    # A link tapped from another app may have cross-site fetch metadata. Only the static
    # top-level Deck shell may be reached this way. API requests still require same origin.
    if request.method=='GET' and request.url.path in ('/','/admin','/static/nibi-desk.html'):
        return None
    if request.headers.get('origin',ORIGIN)!=ORIGIN or request.headers.get('sec-fetch-site','none') not in ('same-origin','none'):
        return 'cross-origin'
    return None

def permitted(request): return rejection(request) is None
@app.middleware('http')
async def only_staff_lan(request:Request,call_next):
    reason=rejection(request)
    if reason: return JSONResponse({'detail':'Staff LAN HTTPS only','reason':reason},status_code=403,headers=NO_STORE)
    if request.method!='GET':
        if request.method!='POST' or request.url.path not in ADMIN_POSTS or request.headers.get('origin')!=ORIGIN or request.url.query:
            return JSONResponse({'detail':'Restricted Deck action'},status_code=405,headers=NO_STORE)
        if request.headers.get('authorization','')=='Bearer nibi-staff-lan-view-only':
            return JSONResponse({'detail':'Admin login required'},status_code=401,headers=NO_STORE)
    response=await call_next(request)
    if request.url.path.startswith('/static/') and request.url.path.endswith(('.jpg','.png','.ico','.webp')):
        response.headers['Cache-Control']='public, max-age=604800'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['X-Frame-Options']='DENY'
    else:
        response.headers.update(NO_STORE)
    return response
def local_viewer(request:Request):
    # Fixed marker is not a secret or a main-app session. Network scope is the authorization.
    if not permitted(request): raise HTTPException(403,'LAN only')
    authorization=request.headers.get('authorization','')
    if authorization=='Bearer nibi-staff-lan-view-only': return {'role':'lan_viewer'}
    if not authorization.lower().startswith('bearer '): raise HTTPException(401,'Login required')
    return current_user(authorization=authorization,token=None,nibi_token=None)
install_desk(app,db,local_viewer)
# Expose ONLY the two read routes; no EzDent-i, no authentication or other write routes.
app.router.routes[:]=[r for r in app.router.routes if getattr(r,'path','') in ('/api/desk/overview','/api/desk/patients') and getattr(r,'methods',set())=={'GET'}]
def subset(row,keys): return {k:row.get(k) for k in keys if k in row}
@app.get('/api/patients/{pid}')
def detail(pid:int,request:Request):
    local_viewer(request)
    if pid<1: raise HTTPException(404,'Patient not found')
    with db() as conn:
        data=load_patient_detail(conn,pid)
    pkeys=('id','name','code','branch','yob','age','phone','address','phone_note','medical_history','notes')
    tkeys=('id','visit_date','category','procedure','treatment','tooth','teeth','doctor','dentist','notes','branch','cost','paid','debt','description','name','service','method','detail','content')
    akeys=('appt_date','appt_time','kind','status','reason','branch')
    return {'patient':subset(data['patient'],pkeys),'treatments':[subset(t,tkeys) for t in data['treatments']],
            'appointments':[subset(a,akeys) for a in data['appointments']],'totals':subset(data['totals'],('debt',))}
# Compatibility endpoint only for default patient list; no unfiltered full-patient data.
@app.get('/api/patients')
def fallback(request:Request,q:str='',offset:int=0,limit:int=16):
    local_viewer(request)
    route=next(x for x in app.router.routes if getattr(x,'path','')=='/api/desk/patients')
    return route.endpoint(request,q,offset,limit,{'role':'lan_viewer'})
@app.get('/')
@app.get('/static/nibi-desk.html')
def deck(request:Request):
    h=(STATIC/'nibi-desk.html').read_text(encoding='utf-8')
    # Never modify public dashboard; replace only the private response.
    old=r"function token\(\)\{try\{return localStorage\.getItem\('nibi_token'\)\|\|sessionStorage\.getItem\('nibi_token'\)\|\|''\}catch\(e\)\{return ''\}\}"
    h,n=re.subn(old,"function token(){return 'nibi-staff-lan-view-only'}",h,count=1)
    if n!=1: raise HTTPException(503,'Deck version incompatible')
    h=h.replace('</head>','<style>#detail-xray,#to-xray{display:none!important}#p3>*:not(.lan-admin){display:none!important}.lan-admin{padding:24px}.lan-admin a{display:inline-block;margin-top:16px;color:#fff}</style></head>',1)
    marker='<section class="page" id="p3" aria-label="X-quang">'
    if marker not in h: raise HTTPException(503,'Deck view incompatible')
    h=h.replace(marker,marker+'<div class="panel lan-admin"><h1>X-quang</h1><p>Quyền quản trị riêng để điều khiển EzDent-i. Không cấp quyền điều khiển cho mạng Wi-Fi.</p><a href="'+REMOTE+'" rel="noreferrer">Mở Deck quản trị (đăng nhập)</a></div>',1)
    return HTMLResponse(h,headers=NO_STORE)
@app.get('/admin')
def admin_deck():
    return HTMLResponse((STATIC/'nibi-desk.html').read_text(encoding='utf-8'),headers=NO_STORE)

@app.get('/api/auth/me')
def auth_me(request:Request):
    user=local_viewer(request)
    if user.get('role')=='lan_viewer': raise HTTPException(401,'Login required')
    return {k:user[k] for k in ('id','username','full_name','role')}

# Allowlisted same-origin requests only. Send to existing loopback server, preserving
# its authentication, authorization, action checks and EzDent concurrency lock.
async def admin_forward(request:Request):
    path=request.url.path
    if path not in ADMIN_POSTS or request.headers.get('origin')!=ORIGIN or request.url.query:
        raise HTTPException(403,'Restricted action')
    authorization=request.headers.get('authorization','')
    if path!='/api/auth/login' and (not authorization.lower().startswith('bearer ') or authorization=='Bearer nibi-staff-lan-view-only'):
        raise HTTPException(401,'Admin login required')
    action=request.headers.get('x-nibi-desk','')
    if path.startswith('/api/desk/') and action!=path.rsplit('/',1)[-1]: raise HTTPException(403,'Explicit Desk action required')
    try: declared=int(request.headers.get('content-length','0'))
    except ValueError: raise HTTPException(400,'Invalid body length')
    if declared<0 or declared>4096: raise HTTPException(413,'Body too large')
    body=bytearray()
    async for chunk in request.stream():
        if len(body)+len(chunk)>4096: raise HTTPException(413,'Body too large')
        body.extend(chunk)
    headers={'Origin':'http://127.0.0.1:8000','Content-Type':'application/json'}
    if authorization: headers['Authorization']=authorization
    if action: headers['X-NiBi-Desk']=action
    try:
        async with httpx.AsyncClient(trust_env=False,follow_redirects=False,timeout=55) as client:
            result=await client.post('http://127.0.0.1:8000'+path,content=bytes(body),headers=headers)
        if 'application/json' not in result.headers.get('content-type','') or len(result.content)>65536:
            raise HTTPException(502,'Unexpected NiBi response')
        return Response(content=result.content,status_code=result.status_code,media_type='application/json',headers=NO_STORE)
    except httpx.HTTPError:
        raise HTTPException(503,'NiBi server unavailable')
for path in sorted(ADMIN_POSTS): app.add_api_route(path,admin_forward,methods=['POST'])

@app.get('/static/{asset}')
def asset(asset:str):
    allowed={'nibi-dental-wallpaper.jpg','nibi-payment-qr-original.jpg'}
    if asset not in allowed: raise HTTPException(404,'Not found')
    return FileResponse(STATIC/asset,headers={'Cache-Control':'public, max-age=604800','X-Content-Type-Options':'nosniff'})
@app.get('/health')
def health():
    return {'status':'ok','scope':'staff-lan-read-only'}
