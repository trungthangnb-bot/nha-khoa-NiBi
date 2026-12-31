"""NiBi Desk: authenticated, read-only, minimized clinic dashboard."""
from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

class DeskXrayPatientIn(BaseModel):
    patient_id: int = Field(gt=0)

class DeskXrayDirectIn(BaseModel):
    name: str = Field(min_length=2,max_length=120)
    yob: int = Field(ge=1900,le=2100)
    request_id: str = Field(min_length=32,max_length=32)
    confirmed: bool = False
    force_new: bool = False

class DeskXrayDirectLookupIn(BaseModel):
    name: str = Field(min_length=2,max_length=120)
    yob: int = Field(ge=1900,le=2100)
    confirmed: bool = False

from datetime import date
import unicodedata

def normalize(value):
    return ''.join(c for c in unicodedata.normalize('NFD',value.lower().replace('đ','d')) if unicodedata.category(c)!='Mn').strip()

def secure_transport(request):
    # Uvicorn supplies authenticated proxy scheme from its trusted proxy configuration.
    # Do not trust arbitrary forwarding headers from the browser.
    host=(request.url.hostname or '').lower()
    peer=request.client.host if request.client else ''
    return request.url.scheme=='https' or (host in ('127.0.0.1','localhost','::1') and peer in ('127.0.0.1','::1'))

def install_desk(app, db, current_user):
    @app.get('/api/desk/overview')
    def overview(request:Request, q:str='', offset:int=0, appt_offset:int=0, user=Depends(current_user)):
        if not request.headers.get("authorization", "").lower().startswith("bearer "):
            raise HTTPException(401, "Bearer authentication required")
        if not secure_transport(request):
            raise HTTPException(403, 'HTTPS required for patient information')
        q=q[:100]
        offset=max(0,min(offset,100000))
        appt_offset=max(0,min(appt_offset,10000))
        today=date.today().isoformat()
        condition='WHERE 1=1'
        params=[]
        if q.strip():
            condition+=' AND (p.code LIKE ? OR p.search_text LIKE ?)'
            params.extend(['%'+q.strip()+'%','%'+normalize(q)+'%'])
        with db() as conn:
            total=int(conn.execute('SELECT COUNT(*) FROM patients p '+condition, params).fetchone()[0])
            patients=conn.execute('''SELECT p.id,p.code,p.name,MAX(t.visit_date) AS last_visit
                FROM patients p LEFT JOIN treatments t ON t.patient_id=p.id '''+condition+
                ''' GROUP BY p.id,p.code,p.name ORDER BY MAX(t.visit_date) IS NULL, MAX(t.visit_date) DESC,p.id DESC LIMIT 4 OFFSET ?''',
                params+[offset]).fetchall()
            statuses=conn.execute('SELECT status,COUNT(*) AS count FROM appointments WHERE appt_date=? GROUP BY status',[today]).fetchall()
            appointments=conn.execute('''SELECT a.patient_id,p.code,p.name,a.kind,a.status,a.appt_time
              FROM appointments a JOIN patients p ON p.id=a.patient_id
              WHERE a.appt_date=? ORDER BY a.appt_time,a.id LIMIT 3 OFFSET ?''',[today,appt_offset]).fetchall()
        counts={str(r['status']):int(r['count']) for r in statuses}
        # No clinical notes, reasons, telephone, address, age, financial amounts, or full records.
        return JSONResponse({'date':today,'total':total,'offset':offset,'appt_offset':appt_offset,
                             'counts':counts,'patients':[dict(r) for r in patients],
                             'appointments':[dict(r) for r in appointments]},
                            headers={'Cache-Control':'no-store, private','Pragma':'no-cache','X-Content-Type-Options':'nosniff'})

    @app.get('/api/desk/patients')
    def desk_patients(request:Request, q:str='', offset:int=0, limit:int=16, user=Depends(current_user)):
        if not request.headers.get("authorization", "").lower().startswith("bearer "):
            raise HTTPException(401, "Bearer authentication required")
        if not secure_transport(request):
            raise HTTPException(403, "HTTPS required for patient information")
        def fold(value):
            value=unicodedata.normalize('NFD',str(value or '').casefold().replace('đ','d'))
            return ' '.join(''.join(c for c in value if unicodedata.category(c)!='Mn').split())
        query=fold(q[:100])
        limit=max(1,min(limit,24))
        offset=max(0,min(offset,100000))
        terms=query.split()
        columns='''SELECT p.id,p.code,p.name,p.yob,p.address,
            (SELECT MAX(t.visit_date) FROM treatments t WHERE t.patient_id=p.id) AS last_visit
            FROM patients p'''
        with db() as conn:
            if not terms:
                total=conn.execute('SELECT COUNT(*) FROM patients').fetchone()[0]
                rows=conn.execute(columns+' ORDER BY last_visit IS NULL,last_visit DESC,p.id DESC LIMIT ? OFFSET ?',[limit,offset]).fetchall()
            else:
                # Lọc sơ bộ trực tiếp bằng SQL (search_text) để không tải toàn bảng từ Turso mỗi lần gõ
                like_sql = ' AND '.join('search_text LIKE ?' for _ in terms[:6])
                like_params = [f'%{t}%' for t in terms[:6]]
                candidates = conn.execute(
                    f'SELECT id, name FROM patients WHERE {like_sql} LIMIT 200',
                    like_params,
                ).fetchall()
                matches=[]
                for row in candidates:
                    n=fold(row['name'])
                    words=n.split()
                    if not words or not all(any(word.startswith(term) for word in words) for term in terms):
                        continue
                    given, surname, middle = words[-1], words[0], words[1:-1]
                    if len(terms) == 1:
                        t = terms[0]
                        if given == t: rank = 0
                        elif given.startswith(t): rank = 1
                        elif t in middle: rank = 2
                        elif any(w.startswith(t) for w in middle): rank = 3
                        elif surname == t: rank = 4
                        elif surname.startswith(t): rank = 5
                        else: rank = 6
                    else:
                        if n == query: rank = 0
                        elif n.endswith(' ' + query): rank = 1
                        elif given in terms: rank = 2
                        elif any(given.startswith(t) for t in terms): rank = 3
                        elif any(any(m.startswith(t) for m in middle) for t in terms): rank = 4
                        elif any(surname.startswith(t) for t in terms): rank = 5
                        else: rank = 6
                    matches.append((rank,given,n,-int(row['id']),int(row['id'])))
                matches.sort()
                total=len(matches)
                ids=[m[4] for m in matches[offset:offset+limit]]
                if ids:
                    found=conn.execute(columns+' WHERE p.id IN ('+','.join('?' for _ in ids)+')',ids).fetchall()
                    by_id={int(r['id']):r for r in found}
                    rows=[by_id[i] for i in ids if i in by_id]
                else:
                    rows=[]
        year=date.today().year
        items=[]
        for row in rows:
            item=dict(row)
            yob=item.pop('yob',None)
            item['age']=year-yob if isinstance(yob,int) and 0<yob<=year else None
            items.append(item)
        return JSONResponse({'total':total,'offset':offset,'items':items},
                            headers={'Cache-Control':'no-store, private','Pragma':'no-cache','X-Content-Type-Options':'nosniff'})

    # Fixed application launch only. No executable path, patient identifier,
    # command-line argument or imaging command may be supplied by the caller.
    import os
    import pathlib
    import threading
    import time
    launch_lock=threading.Lock()
    launch_state={'at':0.0}
    ezdent=pathlib.Path(r'C:\Program Files (x86)\VATECH\EzDent-i\Bin\VTE2Loader32.exe')

    @app.post('/api/desk/open-ezdent')
    def open_ezdent(request:Request,user=Depends(current_user)):
        if not request.headers.get('authorization','').lower().startswith('bearer '):
            raise HTTPException(401,'Bearer authentication required')
        if not secure_transport(request):
            raise HTTPException(403,'HTTPS required')
        if user.get('role')!='admin':
            raise HTTPException(403,'Administrator permission required')
        if request.headers.get('origin')!=str(request.base_url).rstrip('/'):
            raise HTTPException(403,'Same-origin request required')
        if request.headers.get('x-nibi-desk')!='open-ezdent':
            raise HTTPException(403,'Explicit Deck action required')
        if os.name!='nt' or not ezdent.is_file():
            raise HTTPException(503,'EzDent-i is not installed on this PC')
        with launch_lock:
            now=time.monotonic()
            if now-launch_state['at']<8.0:
                return JSONResponse({'status':'recent_request'},headers={'Cache-Control':'no-store'})
            try:
                os.startfile(str(ezdent),'open',cwd=str(ezdent.parent),show_cmd=1)
            except OSError:
                raise HTTPException(503,'Windows could not open EzDent-i')
            launch_state['at']=now
        return JSONResponse({'status':'launch_requested'},headers={'Cache-Control':'no-store'})

    # VATECH PMS SDK v2.0.4: SearchPatient is read-only, /run:ChartNo opens
    # an existing chart. New charts use the user-approved year-only default,
    # explicitly identified by a DOBEST chart number; verify DOB before imaging.
    import re
    import subprocess
    import tempfile
    import xml.etree.ElementTree as ET
    from datetime import datetime
    bridge=pathlib.Path(r'C:\Program Files (x86)\VATECH\EzDent-i\Bin\VTEzBridge32.exe')
    bridge_lock=threading.Lock()

    def normal_name(value):
        return ' '.join(unicodedata.normalize('NFC',str(value or '')).casefold().split())

    def folded_name(value):
        value=unicodedata.normalize('NFD',normal_name(value).replace('đ','d'))
        return ''.join(c for c in value if unicodedata.category(c)!='Mn')

    def search_patient_xml(name):
        root=ET.Element('Request')
        group=ET.SubElement(root,'SearchPatient')
        conditions=[]
        for variant in dict.fromkeys([name,folded_name(name)]):
            conditions.extend([{'LastName':variant},{'Keyword':variant}])
            words=variant.split()
            if len(words)>1:
                conditions.append({'LastName':' '.join(words[:-1]),'FirstName':words[-1]})
                split={'LastName':words[0],'FirstName':words[-1]}
                if len(words)>2: split['MiddleName']=' '.join(words[1:-1])
                conditions.append(split)
        seen=set()
        for condition in conditions:
            k=tuple(sorted(condition.items()))
            if k not in seen:
                ET.SubElement(group,'Search',condition);seen.add(k)
        return root

    def matching_chart_ids(xml_bytes,name,year,exact=False):
        if len(xml_bytes)>8_000_000: raise ValueError('SDK output exceeds limit')
        doc=ET.fromstring(xml_bytes)
        queries=doc.findall('./SearchPatient/Search')
        if not queries: raise ValueError('SDK response not recognized')
        ids=set()
        name_key=normal_name if exact else folded_name
        target=name_key(name)
        for query in queries:
            result_code=query.find('Return')
            if result_code is None: raise ValueError('SDK status missing')
            code=result_code.get('Value')
            if code=='-100037': continue
            if code!='0': raise ValueError('SDK search failed')
            result=query.find('Result')
            if result is None: raise ValueError('SDK result missing')
            patients=result.findall('Patient')
            if int(result.get('Count','-1'))!=len(patients): raise ValueError('SDK count mismatch')
            for p in patients:
                last,mid,first=(p.get('LastName',''),p.get('MiddleName',''),p.get('FirstName',''))
                variants={name_key(' '.join((last,mid,first))),name_key(' '.join((first,mid,last)))}
                if not first and not mid: variants.add(name_key(last))
                if target not in variants: continue
                try: birthyear=datetime.strptime(p.get('Birthdate',''),'%m-%d-%Y').year
                except (TypeError,ValueError): continue
                if birthyear!=year: continue
                chart=p.get('ChartNo','')
                if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',chart):
                    raise ValueError('SDK chart identifier is not safe')
                ids.add(chart)
        return sorted(ids)

    @app.post('/api/desk/find-ezdent')
    def find_ezdent(request:Request,data:DeskXrayPatientIn,user=Depends(current_user)):
        if not request.headers.get('authorization','').lower().startswith('bearer '):
            raise HTTPException(401,'Bearer authentication required')
        if not secure_transport(request) or user.get('role')!='admin':
            raise HTTPException(403,'Administrator HTTPS session required')
        if request.headers.get('origin')!=str(request.base_url).rstrip('/') or request.headers.get('x-nibi-desk')!='find-ezdent':
            raise HTTPException(403,'Same-origin explicit Deck action required')
        if os.name!='nt' or not bridge.is_file():
            raise HTTPException(503,'EzDent-i SDK not installed')
        def reply(status):
            return JSONResponse({'status':status},headers={'Cache-Control':'no-store, private'})
        with db() as conn:
            patient=conn.execute('SELECT name,yob FROM patients WHERE id=?',(data.patient_id,)).fetchone()
        if not patient: raise HTTPException(404,'Patient not found')
        name=' '.join(str(patient['name'] or '').split())
        year=patient['yob']
        if not name or len(name)>120 or not isinstance(year,int) or not 1900<=year<=date.today().year:
            return reply('missing_year')
        if not bridge_lock.acquire(blocking=False): return reply('busy')
        try:
            try:
                with tempfile.TemporaryDirectory(prefix='nibi-ezdent-search-') as directory:
                    inp=pathlib.Path(directory)/'request.xml'
                    out=pathlib.Path(directory)/'result.xml'
                    ET.ElementTree(search_patient_xml(name)).write(inp,encoding='utf-8',xml_declaration=True)
                    subprocess.run([str(bridge),'/in:'+str(inp),'/out:'+str(out)],cwd=str(bridge.parent),
                                   stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                   timeout=12,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),check=False)
                    if not out.is_file(): return reply('sdk_error')
                    ids=matching_chart_ids(out.read_bytes(),name,year)
                if not ids: return reply('no_match')
                if len(ids)!=1: return reply('ambiguous')
                subprocess.Popen([str(bridge),'/run:'+ids[0]],cwd=str(bridge.parent),
                                 stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                return reply('open_requested')
            except (OSError,ValueError,ET.ParseError,subprocess.TimeoutExpired):
                return reply('sdk_error')
        finally:
            bridge_lock.release()


    def create_patient_xml(name,year,chart):
        # DOBEST identifies an estimated day/month; only year is known.
        root=ET.Element('Request')
        group=ET.SubElement(root,'CreatePatient')
        ET.SubElement(group,'Patient',{'ChartNo':chart,'LastName':name,'Birthdate':f'01-01-{year:04d}'})
        return root

    def sdk_request(root, directory, label):
        inp=pathlib.Path(directory)/(label+'-request.xml')
        out=pathlib.Path(directory)/(label+'-result.xml')
        ET.ElementTree(root).write(inp,encoding='utf-8',xml_declaration=True)
        subprocess.run([str(bridge),'/in:'+str(inp),'/out:'+str(out)],cwd=str(bridge.parent),
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       timeout=12,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),check=False)
        if not out.is_file() or out.stat().st_size>8_000_000:
            raise ValueError('SDK result unavailable')
        return out.read_bytes()

    def creation_succeeded(xml_bytes,chart):
        doc=ET.fromstring(xml_bytes)
        entries=doc.findall('./CreatePatient/Patient')
        if len(entries)!=1 or entries[0].get('ChartNo')!=chart:
            return False
        status=entries[0].find('Return')
        return status is not None and status.get('Value')=='0'

    @app.post('/api/desk/create-ezdent')
    def create_ezdent(request:Request,data:DeskXrayPatientIn,user=Depends(current_user)):
        if not request.headers.get('authorization','').lower().startswith('bearer '):
            raise HTTPException(401,'Bearer authentication required')
        if not secure_transport(request) or user.get('role')!='admin':
            raise HTTPException(403,'Administrator HTTPS session required')
        if request.headers.get('origin')!=str(request.base_url).rstrip('/') or request.headers.get('x-nibi-desk')!='create-ezdent':
            raise HTTPException(403,'Same-origin explicit Deck action required')
        if os.name!='nt' or not bridge.is_file() or not ezdent.is_file():
            raise HTTPException(503,'EzDent-i SDK not installed')
        def reply(status):
            return JSONResponse({'status':status},headers={'Cache-Control':'no-store, private'})
        with db() as conn:
            patient=conn.execute('SELECT name,yob FROM patients WHERE id=?',(data.patient_id,)).fetchone()
        if not patient: raise HTTPException(404,'Patient not found')
        name=' '.join(str(patient['name'] or '').split())
        year=patient['yob']
        if not name or len(name)>120 or not isinstance(year,int) or not 1900<=year<=date.today().year:
            return reply('missing_year')
        # Stable chart number prevents duplicate creation on repeat or retry.
        # The DOBEST prefix is visible in EzDent-i and marks an estimated DOB.
        chart=f'NIBI-DOBEST-{data.patient_id}'
        if not bridge_lock.acquire(blocking=False): return reply('busy')
        try:
            try:
                with tempfile.TemporaryDirectory(prefix='nibi-ezdent-create-') as directory:
                    found=matching_chart_ids(sdk_request(search_patient_xml(name),directory,'precheck'),name,year)
                    if found:
                        return reply('already_exists' if len(found)==1 else 'ambiguous')
                    result=sdk_request(create_patient_xml(name,year,chart),directory,'create')
                    if not creation_succeeded(result,chart):
                        return reply('create_unconfirmed')
                    query=ET.Element('Request')
                    ET.SubElement(ET.SubElement(query,'SearchPatient'),'Search',{'ChartNo':chart})
                    confirmed=matching_chart_ids(sdk_request(query,directory,'verify'),name,year)
                    if confirmed!=[chart]:
                        return reply('create_unconfirmed')
                subprocess.Popen([str(bridge),'/run:'+chart],cwd=str(bridge.parent),
                                 stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                return reply('created_open_requested')
            except (OSError,ValueError,ET.ParseError,subprocess.TimeoutExpired):
                return reply('create_unconfirmed')
        finally:
            bridge_lock.release()

    @app.post('/api/desk/create-ezdent-direct')
    def create_ezdent_direct(request:Request,data:DeskXrayDirectIn,user=Depends(current_user)):
        if not request.headers.get('authorization','').lower().startswith('bearer '):
            raise HTTPException(401,'Bearer authentication required')
        if not secure_transport(request) or user.get('role')!='admin':
            raise HTTPException(403,'Administrator HTTPS session required')
        if request.headers.get('origin')!=str(request.base_url).rstrip('/') or request.headers.get('x-nibi-desk')!='create-ezdent-direct':
            raise HTTPException(403,'Same-origin explicit Deck action required')
        if not data.confirmed:
            raise HTTPException(400,'Patient identification confirmation required')
        def reply(status):
            return JSONResponse({'status':status},headers={'Cache-Control':'no-store, private'})
        name=' '.join(unicodedata.normalize('NFC',data.name).split())
        year=data.yob
        if not 1900<=year<=date.today().year or len(name)<2 or len(name)>120 or not any(c.isalpha() for c in name) or not all(c.isalpha() or unicodedata.category(c).startswith('M') or c in " -.'\u2019" for c in name):
            return reply('invalid_details')
        if not re.fullmatch(r'[a-f0-9]{32}',data.request_id):
            return reply('invalid_details')
        if os.name!='nt' or not bridge.is_file() or not ezdent.is_file():
            raise HTTPException(503,'EzDent-i SDK not installed')
        # Separate identity from NiBi patients. Only name/year is passed to EzDent-i.
        chart='NIBI-DOBEST-M-'+data.request_id
        if not bridge_lock.acquire(blocking=False): return reply('busy')
        try:
            try:
                with tempfile.TemporaryDirectory(prefix='nibi-ezdent-direct-') as directory:
                    found=matching_chart_ids(sdk_request(search_patient_xml(name),directory,'precheck'),name,year)
                    if found and not data.force_new:
                        return reply('already_exists' if len(found)==1 else 'ambiguous')
                    # Even for a different person with the same name/year, never retry an existing chart ID.
                    if data.force_new:
                        q=ET.Element('Request')
                        ET.SubElement(ET.SubElement(q,'SearchPatient'),'Search',{'ChartNo':chart})
                        prior=sdk_request(q,directory,'prior')
                        matching_chart_ids(prior,name,year)
                        if ET.fromstring(prior).find('.//Result/Patient') is not None:
                            return reply('create_unconfirmed')
                    result=sdk_request(create_patient_xml(name,year,chart),directory,'create')
                    if not creation_succeeded(result,chart):
                        return reply('create_unconfirmed')
                    query=ET.Element('Request')
                    ET.SubElement(ET.SubElement(query,'SearchPatient'),'Search',{'ChartNo':chart})
                    confirmed=matching_chart_ids(sdk_request(query,directory,'verify'),name,year)
                    if confirmed!=[chart]:
                        return reply('create_unconfirmed')
                subprocess.Popen([str(bridge),'/run:'+chart],cwd=str(bridge.parent),
                                 stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                return reply('created_open_requested')
            except (OSError,ValueError,ET.ParseError,subprocess.TimeoutExpired):
                return reply('create_unconfirmed')
        finally:
            bridge_lock.release()

    @app.post('/api/desk/check-ezdent')
    def check_ezdent(request:Request,data:DeskXrayPatientIn,user=Depends(current_user)):
        if not request.headers.get('authorization','').lower().startswith('bearer '):
            raise HTTPException(401,'Bearer authentication required')
        if not secure_transport(request) or user.get('role')!='admin':
            raise HTTPException(403,'Administrator HTTPS session required')
        if request.headers.get('origin')!=str(request.base_url).rstrip('/') or request.headers.get('x-nibi-desk')!='check-ezdent':
            raise HTTPException(403,'Same-origin explicit Deck action required')
        def reply(status):
            return JSONResponse({'status':status},headers={'Cache-Control':'no-store, private'})
        with db() as conn:
            patient=conn.execute('SELECT name,yob FROM patients WHERE id=?',(data.patient_id,)).fetchone()
        if not patient: raise HTTPException(404,'Patient not found')
        name=' '.join(str(patient['name'] or '').split())
        year=patient['yob']
        if not name or len(name)>120 or not isinstance(year,int) or not 1900<=year<=date.today().year:
            return reply('missing_year')
        if os.name!='nt' or not bridge.is_file(): return reply('sdk_error')
        if not bridge_lock.acquire(blocking=False): return reply('busy')
        try:
            try:
                with tempfile.TemporaryDirectory(prefix='nibi-ezdent-check-') as directory:
                    result=sdk_request(search_patient_xml(name),directory,'check')
                    folded=matching_chart_ids(result,name,year)
                    exact=matching_chart_ids(result,name,year,exact=True)
                if not folded: return reply('new')
                if len(folded)>1: return reply('ambiguous')
                if exact==folded: return reply('existing')
                return reply('possible_match')
            except (OSError,ValueError,ET.ParseError,subprocess.TimeoutExpired):
                return reply('sdk_error')
        finally:
            bridge_lock.release()

    @app.post('/api/desk/check-ezdent-direct')
    @app.post('/api/desk/open-ezdent-direct')
    def check_or_open_direct(request:Request,data:DeskXrayDirectLookupIn,user=Depends(current_user)):
        action=request.url.path.rsplit('/',1)[-1]
        opening=action=='open-ezdent-direct'
        if not request.headers.get('authorization','').lower().startswith('bearer '):
            raise HTTPException(401,'Bearer authentication required')
        if not secure_transport(request) or user.get('role')!='admin':
            raise HTTPException(403,'Administrator HTTPS session required')
        if request.headers.get('origin')!=str(request.base_url).rstrip('/') or request.headers.get('x-nibi-desk')!=action:
            raise HTTPException(403,'Same-origin explicit Deck action required')
        if opening and not data.confirmed:
            raise HTTPException(400,'Explicit confirmation required')
        def reply(status):
            return JSONResponse({'status':status},headers={'Cache-Control':'no-store, private'})
        name=' '.join(unicodedata.normalize('NFC',data.name).split());year=data.yob
        if not 1900<=year<=date.today().year or len(name)<2 or len(name)>120 or not any(c.isalpha() for c in name) or not all(c.isalpha() or unicodedata.category(c).startswith('M') or c in " -.'\u2019" for c in name):
            return reply('invalid_details')
        if os.name!='nt' or not bridge.is_file():return reply('sdk_error')
        if not bridge_lock.acquire(blocking=False):return reply('busy')
        try:
            try:
                with tempfile.TemporaryDirectory(prefix='nibi-ezdent-direct-check-') as directory:
                    result=sdk_request(search_patient_xml(name),directory,'check')
                    folded=matching_chart_ids(result,name,year)
                    exact=matching_chart_ids(result,name,year,exact=True)
                if not folded:return reply('new')
                if len(folded)>1:return reply('ambiguous')
                if exact!=folded:return reply('possible_match')
                if opening:
                    subprocess.Popen([str(bridge),'/run:'+exact[0]],cwd=str(bridge.parent),
                                     stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    return reply('open_requested')
                return reply('existing')
            except (OSError,ValueError,ET.ParseError,subprocess.TimeoutExpired):
                return reply('sdk_error')
        finally:
            bridge_lock.release()
