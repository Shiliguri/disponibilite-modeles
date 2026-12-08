import copy
import csv
import io
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import eccodes as ec

import surveiller_modeles as monitor
from monitoring_sources import (arpege_catalogs,arpege_coverage,ifs_url,
                                monitor_ifs,parse_index,public_request,
                                maximum_from_description,milestones,remember_maximum)

RUN=datetime(2026,12,8,tzinfo=timezone.utc)
BOX=[1.45,1.8,42.85,43.1]


def grib(hour=3,start=0,value=.001,run=RUN):
    h=ec.codes_grib_new_from_samples('regular_ll_sfc_grib2')
    try:
        for key,val in [('centre',98),('dataDate',int(run.strftime('%Y%m%d'))),('dataTime',int(run.strftime('%H%M'))),
                        ('shortName','tp'),('stepType','accum'),('startStep',start),('endStep',hour),
                        ('Ni',2),('Nj',2),('latitudeOfFirstGridPointInDegrees',43),('longitudeOfFirstGridPointInDegrees',1.5),
                        ('latitudeOfLastGridPointInDegrees',43.25),('longitudeOfLastGridPointInDegrees',1.75),
                        ('iDirectionIncrementInDegrees',.25),('jDirectionIncrementInDegrees',.25),('jScansPositively',1)]:ec.codes_set(h,key,val)
        ec.codes_set_values(h,[value]*4)
        return ec.codes_get_message(h)
    finally:ec.codes_release(h)


def index(hour=3,include_tp=True,length=1):
    row={'date':'20261208','time':'0000','step':str(hour),'type':'fc','stream':'oper',
         'levtype':'sfc','param':'tp' if include_tp else '2t','_offset':123,'_length':length}
    return (json.dumps(row)+'\n').encode()


class Response:
    def __init__(self,status,body=b'',headers=None):self.status_code=status;self.body=body;self.content=body;self.headers=headers or {};self.reads=0
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def iter_content(self,size):
        self.reads+=1;yield self.body


class Session:
    def __init__(self,responses):self.responses=responses;self.calls=[]
    def get(self,url,**kwargs):
        self.calls.append((url,kwargs));response=self.responses[url]
        if isinstance(response,Exception):raise response
        return response


class Surveillance(unittest.TestCase):
    def options(self,grid='0.1'):
        return {'provider':'ifs','grid':grid,'run_hours_utc':[0,6,12,18],'milestones_hours':[3],'bbox':BOX}

    def config(self):return {'run_hours_utc':[0,3,6,9,12,18],'milestones_hours':[1,24,51],'bbox':BOX,'lookback_hours':1,'request_spacing_seconds':0}

    def state(self):return {'targets':{},'observed_run_hours':{}}

    def test_ifs_initial_index_with_mixed_steps(self):
        body=index(0)+index(3,include_tp=False)
        rows=parse_index(body,RUN,0,allow_mixed_steps=True)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['step'],'0')
        with self.assertRaises(ValueError):parse_index(body,RUN,0)
        with self.assertRaises(ValueError):parse_index(index(3),RUN,0,allow_mixed_steps=True)
        wrong_date=index(3).replace(b'20261208',b'20261207')
        with self.assertRaises(ValueError):parse_index(index(0)+wrong_date,RUN,0,allow_mixed_steps=True)

    def test_config_preserves_aro_and_adds_four_cycles(self):
        config=json.loads((Path(__file__).resolve().parents[1]/'config.json').read_text())
        self.assertEqual(config['run_hours_utc'],[0,3,6,9,12,18])
        self.assertEqual(config['milestones_hours'],[1,24,51])
        for name in ['ARP','IFS-0.1','IFS-0.25']:
            self.assertEqual(config['models'][name]['run_hours_utc'],[0,6,12,18])
        self.assertEqual(config['models']['ARP']['milestones_hours'],[1,48,'max'])
        self.assertEqual(config['models']['IFS-0.1']['milestones_hours'],[3,96,'max'])

    def test_dynamic_arpege_maximum_without_envelope_axis_labels(self):
        xml=b'<CoverageDescriptions><Envelope/><GeneralGridAxis><gridAxesSpanned>time</gridAxesSpanned><coefficients>0 3600 172800 367200</coefficients></GeneralGridAxis></CoverageDescriptions>'
        self.assertEqual(maximum_from_description(xml,RUN),102)
        xml=b'<CoverageDescriptions><Envelope><upperCorner>42 2 2026-12-12T18:00:00Z</upperCorner></Envelope></CoverageDescriptions>'
        self.assertEqual(maximum_from_description(xml,RUN),114)
        with self.assertRaises(ValueError):maximum_from_description(b'<CoverageDescriptions/>',RUN)

    def test_maximum_changes_do_not_reuse_the_wrong_first_detection(self):
        state=self.state();stamp=monitor.stamp(RUN)
        monitor.event(state,[],'ARP',RUN,60,'PRESENT',stamp,stamp)
        remember_maximum(state,'ARP',RUN,60,[1,48])
        remember_maximum(state,'ARP',RUN,102,[1,48])
        self.assertTrue(state['targets'][f'ARP|{stamp}|60']['superseded_maximum'])
        self.assertFalse(monitor.done(state,'ARP',RUN,102))
        self.assertEqual(state['max_steps'][f'ARP|{stamp}'],102)
        self.assertEqual(remember_maximum(state,'ARP',RUN,48,[1,48]),102)

    def test_ifs_maximum_is_360_or_144_by_cycle(self):
        options={'milestones_hours':[3,96,'max'],'max_step_by_run':{'00':360,'06':144,'12':360,'18':144}}
        for hour in [0,6,12,18]:
            self.assertEqual(milestones(options,[],RUN+timedelta(hours=hour)),[3,96,360 if hour in (0,12) else 144])

    def test_arpege_catalog_and_native_product(self):
        stem='TOTAL_WATER_PRECIPITATION__GROUND_OR_WATER_SURFACE___2026-12-08T00.00.00Z'
        body=('<Capabilities>'+''.join('<CoverageId>'+stem+suffix+'</CoverageId>' for suffix in ['','_PT1H','_PT3H'])+'</Capabilities>').encode()
        ids=arpege_catalogs(body)[monitor.stamp(RUN)]
        self.assertEqual(arpege_coverage(ids,1),stem+'_PT1H')
        self.assertEqual(arpege_coverage(ids,51),stem+'_PT3H')
        with self.assertRaises(ValueError):arpege_catalogs(b'<ExceptionReport/>')

    def test_original_arome_catalog_stays_hourly(self):
        stem=monitor.RR_PREFIX+'2026-12-08T00.00.00Z'
        body=f'<Capabilities><CoverageId>{stem}_PT1H</CoverageId><CoverageId>{stem}_PT3H</CoverageId></Capabilities>'.encode()
        self.assertEqual(monitor.catalogs(body),{monitor.stamp(RUN):stem+'_PT1H'})

    def test_validate_one_hour_three_hours_and_since_run(self):
        self.assertEqual(monitor.validate_grib(grib(1),RUN,1,BOX)['duration'],1)
        with self.assertRaises(ValueError):monitor.validate_grib(grib(3),RUN,3,BOX)
        self.assertEqual(monitor.validate_grib(grib(51,48),RUN,51,BOX,3)['duration'],3)
        self.assertEqual(monitor.validate_grib(grib(24),RUN,24,BOX,None)['duration'],24)

    def test_invalid_run_interval_domain_and_truncated_grib_rejected(self):
        for data,run,hour,box in [(grib(),RUN+timedelta(days=1),3,BOX),
                                   (grib(),RUN,6,BOX),(grib(),RUN,3,[4,5,45,46]),
                                   (grib()[:-4],RUN,3,BOX)]:
            with self.subTest(hour=hour,box=box):
                with self.assertRaises(ValueError):monitor.validate_grib(data,run,hour,box,None)

    def test_zero_precipitation_is_available(self):
        self.assertEqual(monitor.validate_grib(grib(value=0),RUN,3,BOX,None)['end'],3)

    def test_ifs_urls_for_all_four_cycles_and_grids(self):
        for hour in [0,6,12,18]:
            run=RUN+timedelta(hours=hour)
            a=ifs_url(self.options('0.1'),run,51);b=ifs_url(self.options('0.25'),run,51)
            self.assertIn(f'/{hour:02d}z/ifs/0p1/oper/',a)
            self.assertTrue(a.endswith('-51h-oper-fc-sfc'))
            self.assertTrue(b.endswith('-51h-oper-fc'));self.assertIn('/0p25/',b)

    def test_bad_index_is_not_proof_of_absence(self):
        for data in [b'',b'not json',index().replace(b'20261208',b'20261207')]:
            with self.assertRaises((ValueError,TypeError)):parse_index(data,RUN,3)

    def test_range_ignored_truncated_or_oversized_is_rejected(self):
        for response,limit in [(Response(200,b'full global file'),100),
                               (Response(206,b'x',{'Content-Range':'bytes 10-12/100'}),100),
                               (Response(206,b'abc',{'Content-Range':'bytes 10-12/100'}),2)]:
            session=Session({'url':response})
            _,_,_,data,error=public_request(session,'url',(10,12),limit)
            self.assertEqual(data,b'');self.assertTrue(error)

    def test_non_range_200_is_stopped_before_reading_body(self):
        response=Response(200,b'full global file');session=Session({'url':response})
        public_request(session,'url',(10,12));self.assertEqual(response.reads,0)
        self.assertNotIn('apikey',session.calls[0][1]['headers'])

    def run_ifs(self,index_response,grib_response=None):
        options=self.options();url=ifs_url(options,RUN,3)
        state=self.state();monitor.event(state,[],'IFS-0.1',RUN,'catalogue','PRESENT',monitor.stamp(RUN),monitor.stamp(RUN))
        responses={url+'.index':index_response}
        if grib_response is not None:responses[url+'.grib2']=grib_response
        session=Session(responses)
        events=monitor_ifs(self.config(),state,'IFS-0.1',options,session,RUN+timedelta(minutes=10))
        return state,events,session

    def test_index_alone_is_not_a_validated_grib(self):
        _,events,session=self.run_ifs(Response(200,index(length=8)),Response(404))
        self.assertEqual(events[0]['status'],'ABSENT');self.assertEqual(len(session.calls),2)

    def test_404_is_absent_and_technical_failures_indeterminate(self):
        for code in [404,401,403,429,500,503]:
            _,events,_=self.run_ifs(Response(code))
            self.assertEqual(events[0]['status'],'ABSENT' if code==404 else 'INDETERMINE')
        _,events,_=self.run_ifs(TimeoutError())
        self.assertEqual(events[0]['status'],'INDETERMINE')

    def test_full_tp_grib_is_validated_once_without_mf_key(self):
        body=grib();end=123+len(body)-1
        state,events,session=self.run_ifs(Response(200,index(length=len(body))),Response(206,body,{'Content-Range':f'bytes 123-{end}/100000'}))
        self.assertEqual(events[0]['status'],'PRESENT')
        row=state['targets'][f'IFS-0.1|{monitor.stamp(RUN)}|3']
        self.assertIn('(3 h)',row['product']);first=row['first_present']
        for _,kwargs in session.calls:self.assertNotIn('apikey',kwargs['headers'])
        repeated=monitor_ifs(self.config(),state,'IFS-0.1',self.options(),session,RUN+timedelta(minutes=20))
        self.assertEqual(repeated,[]);self.assertEqual(len(session.calls),2);self.assertEqual(row['first_present'],first)

    def test_missing_tp_entry_is_absent_and_malformed_index_indeterminate(self):
        for body,status in [(index(include_tp=False),'ABSENT'),(b'not JSON','INDETERMINE')]:
            _,events,_=self.run_ifs(Response(200,body));self.assertEqual(events[0]['status'],status)

    def test_native_intervals_have_independent_run_lists(self):
        config=self.config();config['models']={'ARO':{'wcs_url':'https://example.invalid'},'ARP':{'provider':'arpege','wcs_url':'https://example.invalid','run_hours_utc':[0,6,12,18]}}
        calls=[]
        def capture(now,hours,lookback):calls.append(hours);return []
        with patch.object(monitor,'candidates',capture):monitor.monitor_wcs(config,self.state())
        self.assertEqual(calls,[[0,3,6,9,12,18],[0,6,12,18]])

    def test_arpege_dedicated_key_and_fallback_validate_the_maximum(self):
        cid='TOTAL_WATER_PRECIPITATION__GROUND_OR_WATER_SURFACE___2026-12-08T00.00.00Z'
        catalog=f'<Capabilities><CoverageId>{cid}</CoverageId></Capabilities>'.encode()
        description=b'<CoverageDescriptions><GeneralGridAxis><gridAxesSpanned>time</gridAxesSpanned><coefficients>0 3600 172800 367200</coefficients></GeneralGridAxis></CoverageDescriptions>'
        config=self.config();config['models']={'ARP':{'provider':'arpege','wcs_url':'https://example.invalid','run_hours_utc':[0,6,12,18],
              'milestones_hours':[1,48,'max'],'api_key_env':'METEOFRANCE_ARPEGE_API_KEY','api_key_fallback_env':'METEOFRANCE_API_KEY'}}
        class WCS(Session):
            def get(self,url,**kwargs):
                self.calls.append((url,kwargs))
                if url.endswith('GetCapabilities'):return Response(200,catalog)
                if url.endswith('DescribeCoverage'):return Response(200,description)
                valid=next(v for k,v in kwargs['params'] if k=='subset' and v.startswith('time('))
                hour=int((monitor.instant(valid[5:-1])-RUN).total_seconds()/3600)
                return Response(200,grib(hour))
        for dedicated,expected in [('TEST_ARP_AUTH','TEST_ARP_AUTH'),('','TEST_SHARED_AUTH')]:
            session=WCS({});state=self.state()
            with patch.dict(os.environ,{'METEOFRANCE_ARPEGE_API_KEY':dedicated,'METEOFRANCE_API_KEY':'TEST_SHARED_AUTH'}),patch.object(monitor,'candidates',return_value=[RUN]),patch('requests.Session',return_value=session):
                events=monitor.monitor_wcs(config,state)
            self.assertEqual([r['milestone'] for r in events],['catalogue',1,48,102])
            self.assertTrue(all(r['status']=='PRESENT' for r in events))
            self.assertTrue(state['targets'][f'ARP|{monitor.stamp(RUN)}|102']['is_maximum'])
            self.assertTrue(all(kwargs['headers']['apikey']==expected for _,kwargs in session.calls))
            self.assertNotIn(expected,json.dumps(events))

    def test_new_rows_preserve_history_precision_and_csv_schema(self):
        state=self.state();events=[];absent=monitor.stamp(RUN+timedelta(hours=7));present=monitor.stamp(RUN+timedelta(hours=7,minutes=10))
        old=monitor.event(state,events,'ARO',RUN,1,'ABSENT',absent,absent)
        monitor.event(state,events,'ARO',RUN,1,'PRESENT',present,present)
        saved=copy.deepcopy(old)
        monitor.event(state,events,'ARP',RUN,51,'PRESENT',present,present)
        self.assertEqual(old,saved);self.assertEqual(old['precision_min'],10)
        with tempfile.TemporaryDirectory() as d:
            monitor.export_report(state,Path(d))
            with (Path(d)/'disponibilites.csv').open(encoding='utf-8-sig') as file:
                reader=csv.DictReader(file)
                self.assertEqual(reader.fieldnames,['model','run','milestone','first_test','last_absent','first_present','precision_min','last_status','last_test'])
                self.assertEqual({r['model'] for r in reader},{'ARO','ARP'})

    def test_ifs_still_runs_when_mf_key_is_missing(self):
        config=self.config();config['models']={'IFS-0.1':self.options()}
        with patch.dict(os.environ,{},clear=True),patch('monitoring_sources.monitor_ifs',return_value=[]) as public:
            self.assertEqual(monitor.monitor(config,self.state()),[]);public.assert_called_once()


if __name__=='__main__':unittest.main()
