"""Supported owned noninteractive workflow. No GUI imports or scientific reimplementation."""
from __future__ import annotations
import argparse,ctypes,hashlib,json,math,os,re,shutil,signal,sqlite3,subprocess,sys,time,traceback
from pathlib import Path
from split_probe_designer.application.preparation import PreparationRequest,prepare_run,register_prepared_run
from split_probe_designer.application.native_export import NativeExportService
from split_probe_designer.io.fasta_io import make_target_record
from split_probe_designer.io._owned_directory import _validate_targets
from split_probe_designer.db.history_db import initialize_history_db
from split_probe_designer.provenance import ProvenanceError,atomic_json,verify_run,export_source_identity,file_identity
from split_probe_designer.process_ownership import process_start_identity,terminate_tree
from split_probe_designer.source_identity import require_current_source_qualified
from split_probe_designer.application.structure_qc_contract import normalize_r5_structure_qc_snapshot
from split_probe_designer.user_config import (
 load_config_template,write_user_config,load_user_config,load_fasta_batch,build_internal_request,
)

SCHEMA='SPD_HEADLESS_REQUEST_V1'
STATUS_SCHEMA='SPD_HEADLESS_STATUS_V1'
EXIT_CODES={'COMPLETE_VERIFIED':0,'COMPLETE_ZERO':0,'FAILED_TECHNICAL':10,'DEFERRED_TIMEOUT':11,'CANCELLED':12,'BLOCKED':13,'INCOMPLETE_EXPORT':14}
class CliCancelled(RuntimeError): pass

def digest(path):
 h=hashlib.sha256()
 with Path(path).open('rb') as f:
  for data in iter(lambda:f.read(4*1024*1024),b''):h.update(data)
 return h.hexdigest()

def package_identity():
 identity=require_current_source_qualified();payload=identity['package_digest']
 return dict(schema=payload['schema'],sha256=payload['sha256'],resources=payload['files'],
             python=os.path.abspath(sys.executable),source_admission=identity['source_admission'])

def _read_object(path):
 p=Path(path)
 if p.is_symlink():raise ValueError('SYMLINK_INPUT')
 value=json.loads(p.read_text())
 if type(value) is not dict:raise ValueError('INVALID_OBJECT')
 return value

def request_digest(request):return hashlib.sha256(json.dumps(request,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def required_tool_names(design_defaults):
 settings=normalize_r5_structure_qc_snapshot(design_defaults)
 engine=settings['full_probe_qc_engine']
 structure_tools={'viennarna':{'RNAfold'},'rnastructure':{'Fold','efn2'},'none':set()}[engine]
 return {'bowtie2','blastn','primer3_core'}|structure_tools

def _bool_flag(value,default=False):
 if value in (None,''):return default
 raw=str(value).strip().lower()
 if raw in ('1','true','yes','on','enabled'):return True
 if raw in ('0','false','no','off','disabled'):return False
 raise ValueError('INVALID_OPTIMIZATION_FLAG')

def optimization_flags(request):
 raw=request.get('experimental_optimization',request.get('optimization_flags',{}))
 if raw is None:raw={}
 if type(raw) is not dict:raise ValueError('INVALID_OPTIMIZATION_FLAGS')
 if raw:
  tm=_bool_flag(raw.get('tm_first_preblast'),True)
  dedup=_bool_flag(raw.get('blast_query_dedup'),True)
  if not tm or not dedup:raise ValueError('OPTIMIZATION_CONTRACT_ALWAYS_ON')
 return dict(schema='SPD_OPTIMIZATION_CONTRACT_V2',
             contract='PRODUCT_ALWAYS_ON_V1',
             product_default='ALWAYS_ON',
             tm_first_preblast=True,
             blast_query_dedup=True,
             defaults=dict(tm_first_preblast=True,blast_query_dedup=True))

def _reject_unauthorized_optimization_keys(value,path='request'):
 if isinstance(value,dict):
  for key,item in value.items():
   next_path=f'{path}.{key}'
   if key in ('_spd_development_optimization_contract','spd_development_optimization_contract'):
    raise ValueError('UNAUTHORIZED_OPTIMIZATION_CONTRACT_KEY: '+next_path)
   if key in ('experimental_optimization','optimization_flags') and path!='request':
    raise ValueError('UNAUTHORIZED_OPTIMIZATION_CONTRACT_KEY: '+next_path)
   if isinstance(key,str) and 'optimization_contract' in key and key.startswith('_'):
    raise ValueError('UNAUTHORIZED_OPTIMIZATION_CONTRACT_KEY: '+next_path)
   _reject_unauthorized_optimization_keys(item,next_path)
 elif isinstance(value,list):
  for index,item in enumerate(value):
   _reject_unauthorized_optimization_keys(item,f'{path}[{index}]')

def validate_request(value):
 if value.get('schema')!=SCHEMA:raise ValueError('INVALID_REQUEST_SCHEMA')
 _reject_unauthorized_optimization_keys(value)
 if value.get('package_sha256')!=package_identity()['sha256']:raise ValueError('PACKAGE_RESOURCE_IDENTITY_MISMATCH')
 prep=value.get('preparation')
 if type(prep) is not dict or type(value.get('targets')) is not list or not value['targets']:raise ValueError('INVALID_PREPARATION_OR_TARGETS')
 if type(prep.get('design_defaults')) is not dict:raise ValueError('INVALID_DESIGN_DEFAULTS')
 normalize_r5_structure_qc_snapshot(prep['design_defaults'])
 records=tuple(make_target_record(x['target_id'],x['target_name'],x['sequence']) for x in value['targets']);_validate_targets(records)
 for x in records:
  if not x.sequence or x.invalid_count:raise ValueError('INVALID_TARGET_SEQUENCE')
 source=Path(value['asset_db_source'])
 if source.is_symlink() or not source.is_file() or digest(source)!=value['asset_db_sha256']:raise ValueError('ASSET_DB_IDENTITY_MISMATCH')
 references=value.get('reference_files');tools=value.get('tools')
 if (type(references) is not dict or not references or type(tools) is not dict
     or set(tools)!=required_tool_names(prep['design_defaults'])):raise ValueError('MISSING_REFERENCE_TOOL_IDENTITIES')
 selector=prep['selector_state'];genome=str(Path(selector['genome_fasta_path']).resolve())
 if references.get(genome)!=selector['genome_fasta_sha256']:raise ValueError('REFERENCE_SNAPSHOT_IDENTITY_MISMATCH')
 for name,expected in references.items():
  p=Path(name)
  if not p.is_absolute() or not p.is_file() or digest(p)!=expected:raise ValueError('REFERENCE_FILE_IDENTITY_MISMATCH: '+name)
 for key in ('resolved_bowtie2_index_prefix','resolved_blast_db_prefix'):
  prefix=selector[key]
  files=[p for p in Path(prefix).parent.glob(Path(prefix).name+'*') if p.is_file()]
  if not files or any(str(p.resolve()) not in references for p in files):raise ValueError('INDEX_IDENTITIES_MISSING: '+key)
 for name,row in tools.items():
  p=Path(row['path'])
  if not p.is_absolute() or not p.is_file() or not os.access(p,os.X_OK) or digest(p)!=row['sha256']:raise ValueError('TOOL_IDENTITY_MISMATCH: '+name)
 optimization_flags(value)
 # The existing worker owns scientific preflight, chemistry, eligibility and computation.
 return records

def _owned_parent(path):
 path=Path(path)
 if path.is_symlink() or '..' in path.parts:raise ValueError('SYMLINK_OR_PARENT_ESCAPE')
 info=path.stat()
 if not path.is_dir() or info.st_uid!=os.getuid() or info.st_mode&0o022:raise ValueError('WORKSPACE_PARENT_NOT_OWNER_ONLY')

def _emit(event,**fields):print(json.dumps(dict(event=event,time=time.time(),**fields),ensure_ascii=False,allow_nan=False),flush=True)

def _cancel(signum,frame):raise CliCancelled('signal '+str(signum))

def _artifact_rows(workspace,root):
 paths=[root/'provenance_manifest.json',root/'run_identity.json',root/'r5_scientific_identity.json']
 paths += [p for p in workspace.iterdir() if p.is_file() and p.name.startswith(('native.fa','plate_export','idt'))]
 return [dict(path=str(p),**file_identity(p)) for p in sorted(set(paths)) if p.is_file()]

def verify_completion(status):
 if type(status) is not dict or status.get('schema')!=STATUS_SCHEMA or status.get('status') not in ('COMPLETE_VERIFIED','COMPLETE_ZERO') or status.get('worker_exit')!=0:raise ProvenanceError('Not a verified completed CLI attempt')
 root=Path(status['run_root']);workspace=Path(status['workspace']);attempt=status['attempt_id']
 if root!=workspace/attempt or root.is_symlink() or workspace.is_symlink():raise ProvenanceError('Attempt root ownership differs')
 context=_read_object(root/'run_context.json')
 if digest(root/'run_context.json')!=status['context_sha256'] or context['run_id']!=attempt or context['design_defaults_snapshot']!=status['effective_settings']:raise ProvenanceError('CLI scientific context/settings differs')
 current_package = package_identity()['sha256']  # Require the current verifier's qualification.
 proof=verify_run(root)
 if current_package != status['package_sha256']:
  executed = proof.get('executed_source_identity', {})
  if executed.get('sha256') != status['package_sha256'] or proof.get('source_identity') != 'SOURCE_VERIFIED':
   raise ProvenanceError('CLI package differs from qualified executed source')
 if proof.get('run_status')!='completed' or proof.get('scientific_database')!='VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1' or proof.get('run_id')!=attempt:raise ProvenanceError('Scientific completion not qualified')
 for row in status['artifacts']:
  p=Path(row['path'])
  if not p.is_relative_to(workspace) or p.is_symlink() or file_identity(p)!={k:row[k] for k in ('sha256','size_bytes')}:raise ProvenanceError('CLI artifact identity differs')
 service=NativeExportService.for_run(root);selected=len(service.selected_rows())
 if selected!=status['selected_count']:raise ProvenanceError('Selected count differs')
 if status['status']=='COMPLETE_ZERO':
  if selected or not service.zero_outcome() or (workspace/'native.fa').exists() or list(workspace.glob('plate_export*')) or list(workspace.glob('idt*')):raise ProvenanceError('Zero/export policy differs')
 else:
  if not selected or export_source_identity(workspace/'native.fa')['linkage_status']!='CAPTURED':raise ProvenanceError('Native export not captured')
  from split_probe_designer.export.plate_order_integrity import verify_plate_export
  # Dual-read only: no historical renaming or inferred migration.
  sidecars = [workspace / name for name in ('plate_export.provenance.json', 'idt.provenance.json')
              if (workspace / name).exists() or (workspace / name).is_symlink()]
  if not sidecars:raise ProvenanceError('Export Provenance missing')
  for sidecar in sidecars:verify_plate_export(sidecar)
 return proof

def execute(request,workspace,attempt_id,timeout=600):
 workspace=Path(workspace).absolute();root=workspace/attempt_id;owned=False;proc=None;start=time.monotonic();phase='validation'
 status=dict(schema=STATUS_SCHEMA,status='BLOCKED',attempt_id=attempt_id,workspace=str(workspace),run_root=str(root),worker_exit=None,selected_count=None,phase=phase,request_sha256=request_digest(request))
 try:
  if sys.platform not in ('linux','darwin'):raise ValueError('OWNED_EXECUTION_UNAVAILABLE')
  if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}',attempt_id):raise ValueError('INVALID_ATTEMPT_ID')
  if type(timeout) not in (int,float) or not math.isfinite(timeout) or timeout<=0:raise ValueError('INVALID_TIMEOUT')
  if os.environ.get('SPLIT_PROBE_EXPERIMENTAL_TM_FIRST') is not None or os.environ.get('SPLIT_PROBE_EXPERIMENTAL_BLAST_DEDUP') is not None:raise ValueError('ENV_OPTIMIZATION_OVERRIDE_NOT_SUPPORTED')
  package=package_identity()
  records=validate_request(request);_owned_parent(workspace.parent)
  if workspace.exists() or workspace.is_symlink():raise FileExistsError('ATTEMPT_WORKSPACE_COLLISION')
  workspace.mkdir(mode=0o700);owned=True;phase='preparation';status['package_sha256']=package['sha256']
  atomic_json(workspace/'request.json',request,immutable=True)
  asset=workspace/'asset.sqlite3';shutil.copyfile(request['asset_db_source'],asset);asset.chmod(0o600)
  history=workspace/'history.sqlite3';initialize_history_db(history)
  prep=dict(request['preparation']);prep.update(targets=records,asset_db_path=str(asset),history_db_path=str(history));prepared=prepare_run(PreparationRequest(**prep),root,run_id=attempt_id);register_prepared_run(prepared,annotation_rows=prepared.request.target_annotations)
  flags=optimization_flags(request)
  env=dict(os.environ,PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=str(Path(__file__).resolve().parent.parent),SPLIT_PROBE_WORKER_OWNER_PID=str(os.getpid()))
  env.pop('SPLIT_PROBE_EXPERIMENTAL_TM_FIRST',None);env.pop('SPLIT_PROBE_EXPERIMENTAL_BLAST_DEDUP',None)
  env['PATH']=os.pathsep.join(dict.fromkeys(str(Path(x['path']).parent) for x in request['tools'].values()))+os.pathsep+env.get('PATH','')
  for name in ('HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME','XDG_DATA_HOME','TMPDIR'):
   p=workspace/name.lower();p.mkdir(mode=0o700);env[name]=str(p)
  command=[sys.executable,'-B','-m','split_probe_designer.jobs.design_run_stub','--run-id',attempt_id,'--output-dir',str(root)];phase='worker';status.update(phase=phase,command=command,status='RUNNING',optimization_flags=flags)
  atomic_json(workspace/'attempt_status.json',status);_emit('phase',phase=phase,attempt_id=attempt_id)
  prepared.validate_ownership();logpath=workspace/'worker_stdout.log';offset=0;worker_start=time.monotonic()
  with logpath.open('x') as log:
   proc=subprocess.Popen(command,env=env,cwd=workspace,stdout=log,stderr=subprocess.STDOUT,start_new_session=True);pin_start=process_start_identity(proc.pid)
   status.update(worker_pid=proc.pid,worker_start=pin_start);atomic_json(workspace/'attempt_status.json',status)
   while proc.poll() is None:
    with logpath.open() as current:
     current.seek(offset)
     for line in current:_emit('worker_stdout',attempt_id=attempt_id,observed=line.rstrip('\n'))
     offset=current.tell()
    if time.monotonic()-worker_start>=timeout:
     status['cleanup']=terminate_tree(proc.pid,include_session=True,expected_start=pin_start);status.setdefault('cleanup_events',[]).append(status['cleanup']);proc.wait(timeout=3);status['status']='DEFERRED_TIMEOUT';status['missing']=True;break
    time.sleep(.1)
   status['worker_exit']=proc.wait(timeout=3)
   status['cleanup']=terminate_tree(proc.pid,include_session=True,expected_start=pin_start)
  if status['status']=='DEFERRED_TIMEOUT':return status
  if status['worker_exit']!=0:status['status']='FAILED_TECHNICAL';return status
  phase='verification';status['phase']=phase;proof=verify_run(root)
  if proof.get('run_status')!='completed' or proof.get('scientific_database')!='VERIFIED_R5_STRUCTURE_AWARE_UNCAPPED_V1':raise ProvenanceError('Worker success not scientifically qualified')
  service=NativeExportService.for_run(root);service.recover();rows=service.selected_rows();status['selected_count']=len(rows)
  if not rows:
   if not service.zero_outcome():raise ProvenanceError('Empty selection without qualified zero')
   status['status']='COMPLETE_ZERO'
  else:
   phase='export';status['phase']=phase;service.publish_native(workspace/'native.fa',rows)
   from split_probe_designer.export.plate_export.cli import main as plate_main
   from contextlib import redirect_stdout,redirect_stderr
   from io import StringIO
   output=StringIO()
   with redirect_stdout(output),redirect_stderr(output):code=plate_main([str(workspace/'native.fa'),'--format','csv','--output',str(workspace/'plate_export')])
   _emit('plate_export_output',attempt_id=attempt_id,observed=output.getvalue())
   if code!=0:raise ProvenanceError('Plate-order conversion failed')
   status['status']='COMPLETE_VERIFIED'
  status.update(effective_settings=prepared.context['design_defaults_snapshot'],context_sha256=digest(root/'run_context.json'),artifacts=_artifact_rows(workspace,root),proof=verify_run(root));verify_completion(status);return status
 except CliCancelled as ex:
  status.update(status='CANCELLED',error=str(ex));return status
 except (OSError,ValueError,KeyError,TypeError,sqlite3.Error,RuntimeError) as ex:
  status.update(status=('INCOMPLETE_EXPORT' if phase=='export' else 'BLOCKED' if phase in ('validation','preparation','verification') else 'FAILED_TECHNICAL'),error=str(ex),error_type=type(ex).__name__);return status
 finally:
  # Block repeat TERM while pinning/reaping the exact child session.
  old=signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGTERM,signal.SIGINT}) if sys.platform in ('linux','darwin') else None
  try:
   if proc is not None and proc.poll() is None:
    status['cleanup']=terminate_tree(proc.pid,include_session=True,expected_start=status.get('worker_start'));proc.wait(timeout=3)
   status.update(phase=phase,elapsed_seconds=time.monotonic()-start)
   if owned:
    atomic_json(workspace/'attempt_status.json',status)
    if status['status'] in ('COMPLETE_VERIFIED','COMPLETE_ZERO'):atomic_json(workspace/'complete_status.json',status,immutable=True)
  finally:
   if old is not None:signal.pthread_sigmask(signal.SIG_SETMASK,old)

def main(argv=None):
 argv=list(sys.argv[1:] if argv is None else argv)
 if argv and argv[0] in ('init','design'):
  return _user_command(argv)
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--identity',action='store_true');p.add_argument('--verify-status');p.add_argument('--request');p.add_argument('--workspace');p.add_argument('--attempt-id');p.add_argument('--timeout',type=float,default=600);p.add_argument('--debug',action='store_true');args=p.parse_args(argv)
 if args.identity:
  try:_emit('identity',identity=package_identity());return 0
  except (OSError,ValueError,KeyError,TypeError,RuntimeError) as ex:_emit('blocked_identity',error=str(ex));return 13
 if args.verify_status:
  try:status=_read_object(args.verify_status);verify_completion(status);_emit('verified_receipt',status=status['status'],attempt_id=status['attempt_id']);return 0
  except (OSError,ValueError,KeyError,TypeError,RuntimeError) as ex:_emit('refused_receipt',error=str(ex));return 13
 if not all((args.request,args.workspace,args.attempt_id)):p.error('--request, --workspace and --attempt-id required')
 previous={s:signal.signal(s,_cancel) for s in (signal.SIGTERM,signal.SIGINT)}
 try:
  try:request=_read_object(args.request);status=execute(request,args.workspace,args.attempt_id,args.timeout)
  except (OSError,ValueError,KeyError,TypeError,RuntimeError) as ex:
   if args.debug:traceback.print_exc()
   status=dict(schema=STATUS_SCHEMA,status='BLOCKED',attempt_id=args.attempt_id,error=str(ex))
  _emit('final',status=status);return EXIT_CODES[status['status']]
 finally:
  for sig,handler in previous.items():signal.signal(sig,handler)

def _user_command(argv):
 root=argparse.ArgumentParser(prog='split-probe-headless',description='User configuration bridge for the qualified headless engine.')
 commands=root.add_subparsers(dest='command',required=True)
 init=commands.add_parser('init',help='write an editable SPD_USER_CONFIG_V1 template')
 init.add_argument('--output',required=True)
 design=commands.add_parser('design',help='run one or more FASTA files sequentially')
 design.add_argument('--config',required=True)
 design.add_argument('--fasta',required=True,nargs='+')
 design.add_argument('--output',required=True)
 design.add_argument('--timeout',type=float,default=600)
 design.add_argument('--debug',action='store_true')
 args=root.parse_args(argv)
 if args.command=='init':
  try:
   target=write_user_config(args.output,load_config_template())
   _emit('config_template',path=str(target.resolve()),schema='SPD_USER_CONFIG_V1');return 0
  except (OSError,ValueError,KeyError,TypeError,RuntimeError) as ex:
   _emit('config_error',error=str(ex));return 13
 try:
  config=load_user_config(args.config)
  batch=load_fasta_batch(args.fasta)
  valid=next((item for item in batch if not item.input_error),None)
  if valid is None:raise ValueError('INVALID_FASTA: no valid records')
  # Resolve qualification, resources, tools, hashes, and the existing request
  # validator before allocating any output directory.
  preflight=build_internal_request(config,[valid.record]);validate_request(preflight)
  output=Path(args.output).expanduser().absolute()
  if output.exists() or output.is_symlink():raise FileExistsError('BATCH_OUTPUT_COLLISION: '+str(output))
  _owned_parent(output.parent);output.mkdir(mode=0o700)
 except (OSError,ValueError,KeyError,TypeError,RuntimeError) as ex:
  if getattr(args,'debug',False):traceback.print_exc()
  _emit('batch_refused',error=str(ex));return 13
 rows=[];failed=False
 for item in batch:
  workspace=output/item.execution_identity
  if item.input_error:
   status=dict(status='BLOCKED',selected_count=None,error=item.input_error)
  else:
   try:
    request=build_internal_request(config,[item.record],package_sha256=preflight['package_sha256'])
    status=execute(request,workspace,item.execution_identity,args.timeout)
   except (OSError,ValueError,KeyError,TypeError,RuntimeError) as ex:
    if args.debug:traceback.print_exc()
    status=dict(status='BLOCKED',selected_count=None,error=str(ex))
  success=status.get('status') in ('COMPLETE_VERIFIED','COMPLETE_ZERO')
  failed=failed or not success
  rows.append(dict(input_fasta=item.source_fasta,record_identifier=item.original_identifier,
                   execution_identity=item.execution_identity,status=status.get('status','BLOCKED'),
                   final_selected_probe_pairs=status.get('selected_count'),output_location=str(workspace),
                   error_message=str(status.get('error') or '')))
 summary=dict(schema='SPD_BATCH_SUMMARY_V1',status='PARTIAL_OR_FAILED' if failed else 'COMPLETE',records=rows)
 atomic_json(output/'batch_summary.json',summary,immutable=True)
 _emit('batch_final',summary=summary)
 return 15 if failed else 0
if __name__=='__main__':raise SystemExit(main())
