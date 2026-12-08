"""Sources ARPEGE WCS et IFS Open Data ; aucune clé MF envoyée à ECMWF."""
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

UTC=timezone.utc
PRECIPITATION_FAMILIES=('TOTAL_PRECIPITATION','TOTAL_PRECIPITATION_AMOUNT',
                        'TOTAL_WATER_PRECIPITATION','TOTAL_RAIN_PRECIPITATION')


def arpege_catalogs(content):
    root=ET.fromstring(content)
    if root.tag.rsplit('}',1)[-1]!='Capabilities':raise ValueError('Catalogue WCS non valide.')
    result={}
    for element in root.iter():
        cid=(element.text or '').strip()
        if element.tag.rsplit('}',1)[-1]!='CoverageId':continue
        match=re.fullmatch(r'([A-Z_]+)__GROUND_OR_WATER_SURFACE___(\d{4}-\d{2}-\d{2}T\d{2}\.\d{2}\.\d{2}Z)(_PT\d+H)?',cid)
        if not match or match[1] not in PRECIPITATION_FAMILIES:continue
        run=datetime.strptime(match[2],'%Y-%m-%dT%H.%M.%SZ').replace(tzinfo=UTC)
        result.setdefault(run.isoformat(timespec='seconds').replace('+00:00','Z'),[]).append(cid)
    return result


def arpege_coverage(ids,hour):
    if not ids:return None
    duration=1 if hour<=48 else 3
    def rank(cid):
        suffix=re.search(r'_PT(\d+)H$',cid)
        period=0 if suffix and int(suffix[1])==duration else 1 if not suffix else 2
        return period,PRECIPITATION_FAMILIES.index(cid.split('__',1)[0]),cid
    return min(ids,key=rank)


def coverage_duration(cid):
    suffix=re.search(r'_PT(\d+)H$',cid)
    return int(suffix[1]) if suffix else None


def arpege_description_ids(content,run,precipitation_ids):
    stamp=run.strftime('%Y-%m-%dT%H.%M.%SZ')
    temperatures=[]
    for element in ET.fromstring(content).iter():
        cid=(element.text or '').strip()
        if element.tag.rsplit('}',1)[-1]=='CoverageId' and cid.startswith('TEMPERATURE__SPECIFIC_HEIGHT_LEVEL_ABOVE_GROUND___'+stamp):temperatures.append(cid)
    # La température décrit normalement toute la prévision, y compris au-delà
    # des RR horaires. Sinon réunir les périodes de précipitations proposées.
    return sorted(set(temperatures))[:1] or sorted(set(precipitation_ids))


def maximum_from_description(content,run):
    root=ET.fromstring(content);hours=[]
    def add(value):
        try:
            if 'T' in value:
                date=datetime.fromisoformat(value.replace('Z','+00:00'))
                if date.tzinfo is None:return
                step=(date-run).total_seconds()/3600
            else:
                number=float(value)
                step=((datetime.fromtimestamp(number,UTC)-run).total_seconds()/3600 if abs(number)>1e9 else number/3600)
            if 0<=step<=384 and abs(step-round(step))<1e-6:hours.append(round(step))
        except (ValueError,OverflowError,OSError):pass
    for axis in root.iter():
        if axis.tag.rsplit('}',1)[-1]!='GeneralGridAxis':continue
        label=next(((e.text or '').strip().lower() for e in axis.iter() if e.tag.rsplit('}',1)[-1]=='gridAxesSpanned'),'')
        if label not in ('time','t'):continue
        for element in axis.iter():
            if element.tag.rsplit('}',1)[-1]=='coefficients':
                for value in (element.text or '').split():add(value)
    if not hours:
        for element in root.iter():
            if element.tag.rsplit('}',1)[-1] in ('upperCorner','endPosition'):
                for value in re.findall(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})',element.text or ''):add(value)
    if not hours or max(hours)<=0:raise ValueError('Échéance maximale non identifiable dans DescribeCoverage.')
    return max(hours)


def milestones(options,defaults,run,maximum=None):
    requested=options.get('milestones_hours',defaults)
    if maximum is None:maximum=options.get('max_step_by_run',{}).get(f'{run.hour:02d}')
    return sorted(set(int(maximum if value=='max' else value) for value in requested if value!='max' or maximum is not None))


def remember_maximum(state,model,run,maximum,fixed):
    from surveiller_modeles import stamp
    key=model+'|'+stamp(run);limits=state.setdefault('max_steps',{})
    old=limits.get(key);maximum=max(int(maximum),int(old or 0))
    if old is not None and old!=maximum:
        previous=state['targets'].get(key+'|'+str(old))
        if previous is not None:
            previous['is_maximum']=False;previous['superseded_maximum']=old not in fixed
    limits[key]=maximum
    current=state['targets'].get(key+'|'+str(maximum))
    if current is not None:
        current['is_maximum']=True;current.pop('superseded_maximum',None)
    return maximum


def public_request(session,url,byte_range=None,max_bytes=4*1024*1024):
    """Requête bornée ; un serveur ignorant Range n’est jamais téléchargé en entier."""
    from surveiller_modeles import stamp
    start=stamp(datetime.now(UTC))
    headers={'Accept':'*/*'}
    if byte_range is not None:
        headers['Range']=f'bytes={byte_range[0]}-{byte_range[1]}'
        headers['Accept-Encoding']='identity'
    status=0
    try:
        with session.get(url,headers=headers,timeout=(10,25),stream=True) as response:
            status=response.status_code
            if status not in (200,206):return start,stamp(datetime.now(UTC)),status,b'',''
            if byte_range is not None:
                begin,end=byte_range
                expected=f'bytes {begin}-{end}/'
                if status!=206 or not response.headers.get('Content-Range','').startswith(expected):
                    return start,stamp(datetime.now(UTC)),status,b'','Réponse Range non conforme ; téléchargement interrompu.'
            chunks=[];size=0
            for block in response.iter_content(64*1024):
                size+=len(block)
                if size>max_bytes:return start,stamp(datetime.now(UTC)),status,b'','Réponse trop volumineuse ; téléchargement interrompu.'
                chunks.append(block)
            data=b''.join(chunks)
            if byte_range is not None and len(data)!=byte_range[1]-byte_range[0]+1:
                return start,stamp(datetime.now(UTC)),status,b'','Réponse Range tronquée.'
            return start,stamp(datetime.now(UTC)),status,data,''
    except Exception:
        return start,stamp(datetime.now(UTC)),0,b'','Erreur réseau ; aucune absence déduite.'


def ifs_url(options,run,hour):
    grid=options['grid'];folder={'0.1':'0p1','0.25':'0p25'}[grid]
    root=options.get('base_url','https://data.ecmwf.int/forecasts').rstrip('/')
    suffix='-sfc' if grid=='0.1' else ''
    return f'{root}/{run:%Y%m%d}/{run:%H}z/ifs/{folder}/oper/{run:%Y%m%d%H}0000-{hour}h-oper-fc{suffix}'


def parse_index(content,run,hour,allow_mixed_steps=False):
    rows=[json.loads(line) for line in content.decode('utf-8').splitlines() if line.strip()]
    if not rows:raise ValueError('Index IFS vide.')
    for row in rows:
        date=str(row.get('date',''));cycle=str(row.get('time','')).zfill(4)
        if date!=run.strftime('%Y%m%d') or cycle!=run.strftime('%H%M') or (not allow_mixed_steps and str(row.get('step'))!=str(hour)):
            raise ValueError('Réseau ou échéance différents dans l’index IFS.')
        if row.get('type')!='fc' or row.get('stream')!='oper':raise ValueError('Produit IFS différent du déterministe oper/fc.')
        if not isinstance(row.get('_offset'),int) or not isinstance(row.get('_length'),int) or row['_offset']<0 or row['_length']<=0:
            raise ValueError('Positions des messages absentes ou invalides dans l’index.')
    selected=[row for row in rows if str(row.get('step'))==str(hour)]
    if not selected:raise ValueError('Échéance demandée absente de l’index IFS.')
    return selected


def record_product(row,period=None,catalogue=False):
    if catalogue:row['product']='Index H+0 surface' if period=='ifs' else 'Catalogue des précipitations'
    elif period:
        row['product']=f'Précipitations H+{period["start"]:g}–H+{period["end"]:g} ({period["duration"]:g} h)'


def monitor_ifs(config,state,model,options,session,now):
    from surveiller_modeles import candidates,done,event,stamp,validate_grib
    events=[]
    hours=options.get('run_hours_utc',config['run_hours_utc'])
    requested=options.get('milestones_hours',config['milestones_hours'])
    box=options.get('bbox',config['bbox'])
    for run in candidates(now,hours,config['lookback_hours']):
        steps=milestones(options,config['milestones_hours'],run)
        maximum=options.get('max_step_by_run',{}).get(f'{run.hour:02d}') if 'max' in requested else None
        if maximum is not None:remember_maximum(state,model,run,maximum,[h for h in requested if isinstance(h,int)])
        pending=[h for h in steps if not done(state,model,run,h)]
        if not pending and done(state,model,run,'catalogue'):continue
        targets=(['catalogue'] if not done(state,model,run,'catalogue') else [])+pending
        for target in targets:
            hour=0 if target=='catalogue' else target
            time.sleep(config.get('request_spacing_seconds',.7))
            begin,end,status,body,error=public_request(session,ifs_url(options,run,hour)+'.index')
            result='INDETERMINE';detail=error or 'Index IFS inaccessible ou non valide.';period=None
            if status==404:
                result='ABSENT';detail='Index IFS absent sur le serveur sondé (HTTP 404).'
            elif status==200 and body:
                try:
                    entries=parse_index(body,run,hour,allow_mixed_steps=(target=='catalogue'))
                    if target=='catalogue':
                        result='PRESENT';detail='Index H+0 surface valide ; ne prouve pas la disponibilité des RR aux autres échéances.'
                    else:
                        selected=[row for row in entries if row.get('param')=='tp' and row.get('levtype')=='sfc']
                        if not selected:
                            result='ABSENT';detail='Paramètre tp au sol absent de l’index valide.'
                        elif len(selected)!=1:raise ValueError('Sélection tp ambiguë.')
                        else:
                            message=selected[0];offset=message['_offset'];length=message['_length']
                            if length>32*1024*1024:raise ValueError('Message tp plus volumineux que la limite prévue.')
                            _,end,status,grib,error=public_request(session,ifs_url(options,run,hour)+'.grib2',
                                                                  (offset,offset+length-1),32*1024*1024)
                            if status==404:
                                result='ABSENT';detail='Index présent mais objet GRIB absent (HTTP 404).'
                            elif status==206 and grib and not error:
                                period=validate_grib(grib,run,hour,box,expected_duration=None)
                                result='PRESENT';detail='GRIB tp validé : réseau, échéance, cumul natif, domaine et valeurs.'
                            else:detail=error or 'Téléchargement du message GRIB non confirmé.'
                except Exception as exc:
                    result='INDETERMINE';detail='Réponse IFS reçue mais validation échouée : '+str(exc)[:160]
            row=event(state,events,model,run,target,result,begin,end,status,detail)
            if target==maximum:row['is_maximum']=True
            if result=='PRESENT':
                record_product(row,period='ifs' if target=='catalogue' else period,catalogue=target=='catalogue')
                discovery=state.setdefault('observed_run_hours',{}).setdefault(model,[])
                discovery[:]=sorted(set(discovery)|{run.hour})
            label='catalogue' if target=='catalogue' else f'H+{target:02d}'
            print(f'{model} {run:%Y%m%d%H} {label} : {result}')
    return events
