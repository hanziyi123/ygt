"""Isolated, site-independent tests of evidence, masks and real training."""
import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import console_app as app
from process_constraints import Evidence

HEAD = {"X-Console":"local"}


class ProcessTests(unittest.TestCase):
    def test_map(self):
        e = Evidence()
        e.table([['区域','点位/位号','关联设备'],
                 ['上游','TI-120','A-21'],['下游','PIC-330','B-82'],
                 ['下游','SN-345 (SN345_*)','B-82'],['旁路','FI-450','C-14'],
                 ['顶部报警栏','AI-502','B-82']], 'p1')
        e.arrows('A-21 → M-91 → B-82','p2')
        cfg = e.screen('009_PIC_330.PV',['009_TE_120.PV','SN345_test','AI502','FT450'])
        self.assertEqual(set(cfg['kept']),{'009_TE_120.PV','SN345_test'})
        self.assertIn('M91',cfg['kept']['009_TE_120.PV'])
        self.assertEqual(set(cfg['removed']),{'AI502','FT450'})
        self.assertFalse(e.screen('TI120',['PIC330'])['kept'])
        self.assertRaises(ValueError,e.screen,'TI120',['PIC330'],{'FI450':True})
        self.assertRaises(ValueError,e.screen,'ZZ999',['FI450'])

    def setUp(self):
        self.client = app.app.test_client()
        self.ev = Evidence()
        self.ev.table([['Source','Target'],['flow','state'],['state','out']], 'p2')
        self.cfg = dict(source='demo',time='clock',columns=['out','feed','flow'],target='state',
                        interval='30s',maxlag=6,until='')
        self.addCleanup(app.documents.pop,'example-token',None)
        app.documents['example-token'] = 'demo',self.ev

    def post(self, path='check', **opts):
        return self.client.post('/api/'+path,headers=HEAD,json=self.cfg|opts)

    def test_screen(self):
        self.assertEqual(len(self.post().json['columns']),4)
        self.assertEqual(self.post().json['mode'],'data')
        self.assertEqual(self.post(process='example-token').json['columns'],['flow','state'])
        self.assertEqual(self.post(process='example-token',overrides={'flow':False,'out':True}).json['columns'],
                         ['state','out'])
        self.assertEqual(self.post(process='example-token',columns=['out']).status_code,400)
        self.assertEqual(self.post(mode='process').status_code,400)
        self.assertEqual(self.post(process='gone').status_code,400)
        self.assertEqual(self.post(process='example-token',overrides={'foo':True}).status_code,400)
        app.documents['example-token']='unrelated',self.ev
        self.assertEqual(self.post(process='example-token').status_code,400)
        self.assertEqual(len(self.post().json['columns']),4)

    def test_missing_or_invalid(self):
        for data in [dict(source='demo'),dict(source='demo', pdf=(io.BytesIO(b'bad'),'foo.pdf'),
                diagram=(io.BytesIO(b'bad'),'foo.png'))]:
            self.assertEqual(self.client.post('/api/process',headers=HEAD,data=data).status_code,400)

    @unittest.skipUnless(os.getenv('TEST_TRAIN'), 'Set TEST_TRAIN=1 to run training')
    def test_worker(self):
        with tempfile.TemporaryDirectory() as root, patch.object(app,'RUNS',Path(root)),patch.object(app,'job',{}):
            state=self.post('run',process='example-token').json
            for _ in range(180):
                if state['state']!='running':
                    break
                time.sleep(1)
                state=self.client.get('/api/job').json
            self.assertEqual(state['state'],'finished',state)
            folder=Path(root)/state['id']
            self.assertEqual(app.read_json(folder/'graph.json')['nodes'],['flow','state'])
            self.assertEqual(set(app.read_json(folder/'process.json')['removed']),{'feed','out'})
            self.assertEqual(app.read_json(folder/'run.json')['mode'],'process')


if __name__=='__main__':
    unittest.main()
