import copy,unittest
from graph_archive import rich
from reference_originals import ensure_reference_originals


class Native:
    def __init__(self):
        def row(pid,label,text):return {'id':pid,'type':'table_row','table_row':{'cells':[rich(label),rich(text)]}}
        self.rows={'page':[{'id':'ref','type':'heading_2','heading_2':{'rich_text':rich('레퍼런스분석(원문)')}}],
                   'ref':[{'id':'cols','type':'column_list'}],
                   'cols':[{'id':'col','type':'column'}],
                   'col':[{'id':'left','type':'table'},{'id':'right','type':'table'}],
                   'left':[row('url','링크','url'),row('caption','릴스 본문(원문)','  • 원래 하이픈')],
                   'right':[row('t','대제목',''),row('h','후킹',''),row('b','본문','음성 원문'),row('c','CTA','')]}
        self.writes=0;self.bad_readback=False
    def children(self,pid):return copy.deepcopy(self.rows[pid])
    def request(self,method,path,body=None):
        pid=path.split('/')[-1]
        row=next(r for rows in self.rows.values() for r in rows if r['id']==pid)
        if method=='PATCH':
            self.writes+=1;row['table_row']=copy.deepcopy(body['table_row'])
        answer=copy.deepcopy(row)
        if method=='GET' and self.bad_readback:answer['table_row']['cells'][1]=rich('불일치')
        return answer


class ReferenceOriginalTests(unittest.TestCase):
    def setUp(self):
        self.n=Native();self.s={'references':[{'code':'a','label':'원문'}]}
        self.x={'a':{'url':'url','caption':'- 원래 하이픈','transcript':'음성 원문'}}
    def test_fresh_write_repair_readback_and_reuse_without_writes(self):
        with self.assertRaisesRegex(ValueError,'문자 불일치'):
            ensure_reference_originals(self.n,'page',self.s,self.x)
        self.assertEqual(self.n.writes,0)
        receipt=ensure_reference_originals(self.n,'page',self.s,self.x,repair=True)
        self.assertEqual((receipt['checked_cells'],receipt['repaired_cells']),(5,1))
        self.assertEqual(ensure_reference_originals(self.n,'page',self.s,self.x)['repaired_cells'],0)
        self.assertEqual(self.n.writes,1)
    def test_wrong_source_and_failed_readback_stop(self):
        with self.assertRaisesRegex(ValueError,'URL 귀속'):
            ensure_reference_originals(self.n,'page',self.s,{'a':dict(self.x['a'],url='other')},repair=True)
        self.assertEqual(self.n.writes,0)
        self.n.bad_readback=True
        with self.assertRaisesRegex(ValueError,'복원 재조회'):
            ensure_reference_originals(self.n,'page',self.s,self.x,repair=True)
