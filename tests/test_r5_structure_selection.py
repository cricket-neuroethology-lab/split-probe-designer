from __future__ import annotations
import copy,itertools,json,random,sqlite3,unittest
from split_probe_designer.jobs import design_run_stub as w
from split_probe_designer.jobs import structure_selection as s

C=dict(mode=s.MODE,executable='/qualified/RNAfold',temperature_c=37.0,warn_threshold=3.0,reject_threshold=8.0)

def row(cid,start,end,score=90,target='T'):
 return dict(candidate_id=cid,target_id=target,anchor_id=cid+'A',tile_start_1based=start,tile_end_1based=end,
             selection_score=score,subset_weight=score,subset_penalty=100-score,
             left_probe_seq='ACGT'*6+'A',right_probe_seq='TGCA'*6+'T',left_augmented_seq='GGTACGCGAAA'+'ACGT'*6+'A',right_augmented_seq='TGCA'*6+'T'+'AAAGGTAGGTGTAA')

def evidence(r,reject=False):
 strands=[]
 for arm,seq in zip(('P1','P2'),(r['left_augmented_seq'],r['right_augmented_seq'])):
  energy=-9.0 if reject and arm=='P1' else -1.0;db='.'*len(seq);probe_id=r['candidate_id']+'::'+arm
  d=dict(status='ok',probe_seq_full=seq,probe_id=probe_id,rnafold_executable=C['executable'],temperature_c=37.0,energy_kcal_mol=energy,structure_dot_bracket=db,stdout=f'>{probe_id}\n{seq}\n{db} ({energy:.2f})\n',stderr='')
  strands.append(dict(engine='viennarna',probe_id=probe_id,mfe_kcal_mol=energy,score_raw=abs(energy),penalty=abs(energy),paired_count=0,unpaired_count=len(seq),paired_fraction=0.0,max_stem_bp=0,max_loop_nt=len(seq),structure_dot_bracket=db,alert_level='reject' if energy==-9 else 'none',detail_json=d))
 return dict(cache_key=s.digest(dict(P1=r['left_augmented_seq'],P2=r['right_augmented_seq'],contract=C)),outcome='REJECT' if reject else 'PASS',strands=strands)

class R5Tests(unittest.TestCase):
 def run_lazy(self,rows,rejected=()):
  calls=[]
  def evaluate(r):calls.append(r['candidate_id']);return evidence(r,r['candidate_id'] in rejected)
  final,outcomes,rounds=s.lazy_select(rows,w._weighted_interval_schedule_rows,evaluate,contract=C)
  return final,outcomes,rounds,calls
 def test_no_rejection_same_production_objective(self):
  rows=[row('a',1,30),row('b',25,50,95),row('c',51,80)]
  final,_,rounds,_=self.run_lazy(rows)
  self.assertEqual(final,s.schedule(rows,w._weighted_interval_schedule_rows));self.assertEqual(len(rounds),1)
 def test_none_finalization_uses_existing_nonoverlap_objective(self):
  rows=[row('lower',1,52,80),row('winner',1,52,90),row('adjacent',53,104,70)]
  final=s.schedule(rows,w._weighted_interval_schedule_rows)
  self.assertEqual([r['candidate_id'] for r in final],['winner','adjacent'])
  self.assertEqual([r['selection_score'] for r in final],[90,70])
 def test_rejected_initial_winner_replaced_not_postfiltered(self):
  final,_,rounds,_=self.run_lazy([row('bad',1,52,100),row('good',1,52,80)],{'bad'})
  self.assertEqual([r['candidate_id'] for r in final],['good']);self.assertEqual(len(rounds),2)
 def test_sequential_replacements(self):
  rows=[row('a',1,52,99),row('b',1,52,98),row('c',1,52,97),row('d',1,52,96)]
  final,_,rounds,calls=self.run_lazy(rows,{'a','b','c'});self.assertEqual([x['candidate_id'] for x in final],['d']);self.assertEqual(len(rounds),4);self.assertEqual(calls,['a','b','c','d'])
 def test_zero_50_51_64_75_and_80_across_targets_no_cap(self):
  for n in (0,50,51,64,75,80):
   rows=[row(str(i),1+60*i,52+60*i,target='T'+str(i%2)) for i in range(n)]
   final,outcomes,_,_=self.run_lazy(rows);self.assertEqual(len(final),n);self.assertEqual(len(outcomes),n)
 def test_empty_all_reject_legitimate_zero(self):
  for rows,bad in (([],set()),([row('a',1,52)],{'a'})):
   final,_,rounds,_=self.run_lazy(rows,bad);self.assertEqual(final,[]);self.assertTrue(rounds[-1]['converged'])
 def test_stable_ties_input_permutations(self):
  rows=[row('b',1,52),row('a',1,52),row('c',53,104)]
  ids=None
  for permutation in itertools.permutations(rows):
   got=[r['candidate_id'] for r in self.run_lazy(list(permutation))[0]]
   if ids is None:ids=got
   self.assertEqual(ids,got)
 def test_bruteforce_and_eager_oracles_100_random_instances(self):
  rng=random.Random(615665)
  for _ in range(100):
   rows=[row(str(i),rng.randint(1,10),20,rng.randint(1,100),target=str(i%2)) for i in range(8)]
   for r in rows:r['tile_end_1based']=r['tile_start_1based']+rng.randint(1,5)
   bad={r['candidate_id'] for r in rows if rng.random()<.4};eligible=[r for r in rows if r['candidate_id'] not in bad]
   final,_,_,_=self.run_lazy(rows,bad);eager=s.schedule(eligible,w._weighted_interval_schedule_rows)
   self.assertEqual([r['candidate_id'] for r in final],[r['candidate_id'] for r in eager])
   optimum=0
   for mask in range(1<<len(eligible)):
    subset=[r for i,r in enumerate(eligible) if mask>>i&1]
    feasible=all(a['target_id']!=b['target_id'] or a['tile_end_1based']<b['tile_start_1based'] or b['tile_end_1based']<a['tile_start_1based'] for a,b in itertools.combinations(subset,2))
    if feasible:optimum=max(optimum,sum(r['selection_score'] for r in subset))
   self.assertEqual(sum(r['selection_score'] for r in final),optimum)
 def test_nan_inf_bool_invalid_identity_duplicates(self):
  for key,value in [('selection_score',float('nan')),('subset_weight',float('inf')),('subset_penalty',True),('target_id',''),('anchor_id',None),('tile_start_1based',True)]:
   r=row('a',1,52);r[key]=value
   with self.subTest(key=key,value=value),self.assertRaises(s.StructureSelectionError):self.run_lazy([r])
  with self.assertRaises(s.StructureSelectionError):self.run_lazy([row('a',1,52),row('a',53,104)])
 def test_partial_tool_failed_corrupt_energy_structures(self):
  r=row('a',1,52)
  changes=[('score_raw',float('nan')),('mfe_kcal_mol',True),('alert_level','error'),('structure_dot_bracket','('),('score_raw',False)]
  for key,value in changes:
   ev=evidence(r);ev['strands'][0][key]=value
   with self.subTest(key=key),self.assertRaises(s.StructureSelectionError):s.validate_pair(ev,r,C)
  for detailkey,value in [('status','error'),('probe_seq_full','ACGT'),('temperature_c',38),('stdout','corrupt'),('rnafold_executable','other')]:
   ev=evidence(r);ev['strands'][0]['detail_json'][detailkey]=value
   with self.subTest(key=detailkey),self.assertRaises(s.StructureSelectionError):s.validate_pair(ev,r,C)
  ev=evidence(r);ev['strands'].pop()
  with self.assertRaises(s.StructureSelectionError):s.validate_pair(ev,r,C)
  def timeout(r):raise TimeoutError('bounded operational failure')
  with self.assertRaises(TimeoutError):s.lazy_select([r],w._weighted_interval_schedule_rows,timeout,contract=C)
 def test_modes_explicit_no_arbitrary_numeric_cap(self):
  self.assertFalse(s.enabled({}));self.assertTrue(s.enabled({'design_defaults_snapshot':{'scientific_selection_mode':s.MODE}}))
  for key in s.CAP_KEYS:
   for val in (0,50,500,1000):
    with self.subTest(key=key,val=val),self.assertRaises(s.StructureSelectionError):s.enabled({'design_defaults_snapshot':{'scientific_selection_mode':s.MODE,key:val}})
 def test_midbatch_trigger_failure_rollback_and_new_run_retry(self):
  conn=sqlite3.connect(':memory:');conn.execute('CREATE TABLE child_candidate(candidate_id TEXT PRIMARY KEY)');s.schema(conn)
  rows=[row('a',1,52),row('b',53,104)];parents={r['candidate_id']:r for r in rows};conn.executemany('INSERT INTO child_candidate VALUES (?)',[(r['candidate_id'],) for r in rows]);conn.commit()
  conn.execute("CREATE TRIGGER fail_second BEFORE INSERT ON r5_structure_outcome WHEN NEW.candidate_id='b' BEGIN SELECT RAISE(ABORT,'test failure');END")
  outcomes={r['candidate_id']:evidence(r) for r in rows};trace=dict(iteration=1)
  with self.assertRaises(sqlite3.IntegrityError):s.persist_round(conn,trace,outcomes,parents)
  self.assertEqual(conn.execute('SELECT count(*) FROM r5_structure_outcome').fetchone()[0],0);self.assertEqual(conn.execute('SELECT count(*) FROM r5_selection_iteration').fetchone()[0],0)
  conn.execute('DROP TRIGGER fail_second');s.persist_round(conn,trace,outcomes,parents);self.assertEqual(conn.execute('SELECT count(*) FROM r5_structure_outcome').fetchone()[0],2)
  s.persist_round(conn,trace,outcomes,parents);self.assertEqual(conn.execute('SELECT count(*) FROM r5_structure_outcome').fetchone()[0],2)
  with self.assertRaises(s.StructureSelectionError):s.persist_round(conn,dict(iteration=2),{'orphan':evidence(rows[0])},parents)

 def test_final_atomic_rollback_idempotent_resume(self):
  conn=sqlite3.connect(':memory:');conn.row_factory=sqlite3.Row
  conn.execute('CREATE TABLE child_candidate(candidate_id TEXT PRIMARY KEY)');s.schema(conn)
  conn.execute('CREATE TABLE display_candidate_subset(candidate_id TEXT PRIMARY KEY,rank_index INTEGER)')
  conn.execute('INSERT INTO r5_selection_contract VALUES (?,?,?,0)',('run',s.MODE,'{}'));conn.commit()
  rows=[dict(candidate_id='a',rank_index=1),dict(candidate_id='b',rank_index=2)]
  def writer(c,rs):c.executemany('INSERT INTO display_candidate_subset VALUES (?,?)',[(r['candidate_id'],r['rank_index']) for r in rs])
  conn.execute("CREATE TRIGGER final_failure BEFORE INSERT ON display_candidate_subset WHEN NEW.candidate_id='b' BEGIN SELECT RAISE(ABORT,'midfinal');END")
  with self.assertRaises(sqlite3.IntegrityError):s.persist_final(conn,rows,'run',writer)
  self.assertEqual(conn.execute('SELECT count(*) FROM display_candidate_subset').fetchone()[0],0)
  self.assertEqual(conn.execute('SELECT completed FROM r5_selection_contract').fetchone()[0],0)
  conn.execute('DROP TRIGGER final_failure');s.persist_final(conn,rows,'run',writer);s.persist_final(conn,rows,'run',writer)
  self.assertEqual(conn.execute('SELECT count(*) FROM display_candidate_subset').fetchone()[0],2)
  with self.assertRaises(s.StructureSelectionError):s.persist_final(conn,rows[:1],'run',writer)

 def test_production_adapter_timeout_exit_corrupt_output_are_indeterminate(self):
  import subprocess,tempfile
  from unittest.mock import patch
  from pathlib import Path
  from split_probe_designer.full_probe_qc import viennarna_adapter as adapter
  r=row('a',1,52);seq=r['left_augmented_seq']
  failures=[subprocess.TimeoutExpired(['RNAfold'],60),subprocess.CompletedProcess(['RNAfold'],2,stdout='',stderr='exit failed'),subprocess.CompletedProcess(['RNAfold'],0,stdout='corrupt',stderr='')]
  for failure in failures:
   with self.subTest(failure=failure),tempfile.TemporaryDirectory() as tmp,patch.object(adapter,'_resolve_executable',return_value=C['executable']),patch('split_probe_designer.full_probe_qc.viennarna_adapter.run_recorded',side_effect=failure if isinstance(failure,Exception) else None,return_value=failure):
    result=adapter.evaluate_single_impl(probe_id='a::P1',probe_seq_full=seq,work_dir=Path(tmp),config={'timeout_seconds':60})
    self.assertEqual(result['detail_json']['status'],'error')
    with self.assertRaises(s.StructureSelectionError):s.validate_single(result,seq,C)
 def test_no_pair_delta_tm_hard_filter(self):
  r=row('a',1,52);r.update(eval_status='completed',left_tm=61.6,right_tm=66.4)
  filtered,_=w._apply_tm_filters_and_preference(run_context={'design_defaults_snapshot':{'primer3':{'tm_min':61.5,'tm_pref':64,'tm_max':66.5}}},candidate_primer3_rows=[r],emit=lambda _:None)
  self.assertEqual(len(filtered),1)
 def test_two_arm_rejection_missing_assembly_and_nonfinite_metrics(self):
  r=row('a',1,52);ev=evidence(r)
  for key,value in [('paired_count',True),('paired_fraction',float('nan')),('max_loop_nt',float('inf'))]:
   bad=copy.deepcopy(ev);bad['strands'][1][key]=value
   with self.subTest(key=key),self.assertRaises(s.StructureSelectionError):s.validate_pair(bad,r,C)
  bad=copy.deepcopy(r);bad['left_augmented_seq']='ACGT'+bad['left_probe_seq']
  with self.assertRaises(s.StructureSelectionError):s.validate_pair(evidence(bad),bad,C)
  ev=evidence(r,True);ev['strands']=list(reversed(ev['strands']))
  with self.assertRaises(s.StructureSelectionError):s.validate_pair(ev,r,C)
