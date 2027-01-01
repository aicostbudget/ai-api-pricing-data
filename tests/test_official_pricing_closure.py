import copy, hashlib, json, re, subprocess, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def digest(row):return hashlib.sha256(json.dumps(row,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def read(path):return json.loads((ROOT/path).read_text(encoding='utf-8'))
SCOPE=read('tests/fixtures/official-pricing-repair-scope.json')
CHECKPOINT=SCOPE['event_checkpoints'][-1]
ARGON_EXTENSION=SCOPE['argon_event_extension']
MISTRAL_EXTENSION=SCOPE['mistral_large_4_standard_extension']
OPENAI_12H_EXTENSION=SCOPE['openai_12h_cache_write_extension']
OPENAI_EU_EXTENSION=SCOPE['openai_eu_residency_extension']
TTS_CACHE_EXTENSION=SCOPE['gemini_38_tts_cache_removal_extension']
BACKFILL_EXTENSION=SCOPE['model_added_backfill_extension']
KIMI_K2_EXTENSION=SCOPE['kimi_k2_lifecycle_extension']
MISTRAL_LIST_CUT_EXTENSION=SCOPE['mistral_large_4_list_cut_extension']
MISTRAL_REVERIFY_1123=SCOPE['mistral_large_4_reverify_1123_extension']
MISTRAL_REVERIFY_1222=SCOPE['mistral_large_4_reverify_1222_extension']
GROK_QUALITY_EXTENSION=SCOPE['grok_imagine_quality_retirement_extension']
GEMINI_25_EXTENSION=SCOPE['gemini_25_shutdown_redirect_extension']
P3_EXTENSION=SCOPE['p3_providers_model_added_extension']
SCHEDULED_EXTENSION=SCOPE['scheduled_price_change_backfill_extension']
REVERIFY_1105_EXTENSION=SCOPE['reverify_2026_11_05_extension']
ROSALIND_EXTENSION=SCOPE['gpt_6_rosalind_model_added_extension']
LEGACY_LIFECYCLE_EXTENSION=SCOPE['openai_legacy_lifecycle_extension']
CYBER_55_EXTENSION=SCOPE['gpt_5_5_cyber_lifecycle_extension']
CYBER_MODELS_EXTENSION=SCOPE['openai_cyber_models_added_extension']
OMNI_EXTENSION=SCOPE['gemini_omni_models_added_extension']
MINIMAX_EXTENSION=SCOPE['minimax_models_added_extension']
FABLE_52_EXTENSION=SCOPE['claude_fable_mythos_5_2_models_added_extension']
NOVA_SONIC_EXTENSION=SCOPE['nova_sonic_models_added_extension']
GEMINI_1113_EXTENSION=SCOPE['gemini_2026_11_13_event_extension']
H3_IMAGE_EXTENSION=SCOPE['minimax_h3_image_models_added_extension']
MUSE_EMBER_EXTENSION=SCOPE['muse_ember_models_added_extension']
GPT_62_QWEN4_EXTENSION=SCOPE['gpt_6_2_qwen4_max_models_added_extension']
NEON_EXTENSION=SCOPE['gemini_4_neon_model_added_extension']
GENIE_EXTENSION=SCOPE['genie_4_model_added_extension']
GEMINI_25_RETIREMENT_EXTENSION=SCOPE['gemini_25_retirement_2026_12_01_extension']
GEMINI_1201_PRICE_EXTENSION=SCOPE['gemini_4_argon_carbon_2026_12_01_price_extension']
REVERIFY_1202_REDIRECT=SCOPE['reverify_2026_12_02_redirect_extension']
OPENAI_PRICE_1202_EXTENSION=SCOPE['openai_price_update_2026_12_02_extension']
SOL_LIST_PRICE_1202=SCOPE['gpt_5_6_sol_list_price_2026_12_02_extension']
SOL_REVERIFY_1228=SCOPE['gpt_5_6_sol_reverify_2026_12_28_extension']
SPARK_13_CONTRIBUTOR_1217=SCOPE['meta_spark_13_contributor_removal_20261217_extension']
COVERAGE_AUDIT_EXTENSION=SCOPE['coverage_audit_20261207_extension']
EVENTS_PATH='data/price-change-events/events.jsonl'
DEEPSEEK_METADATA_APPROVAL={
 'identity':'deepseek/deepseek-flash',
 'source_commit':'b62468ef02e503580d73d356b215544502f7b685',
 'release_source_commit':'e4afd15322288414ca21383e9e5423cb072cab98',
 'release_artifact_commit':'afaf948039137109d709a86cf2f7883b389c3cec',
 'release_plan':'release-plans/pricing-2026-10-18-e9949baa8651.json',
 'changed_file':'data/models/deepseek/deepseek-flash.json',
 'canonical_before_sha256':'eaa07a2dc89c6572ade345861d435b003fbb3dd83ccc0eb677c064f9e632d8a8',
 'canonical_after_sha256':'af2bf1d7a82930a7157a664dba986636668138e54661edeaeb2e75ec5624112c',
 'published_before_sha256':'d635ef5e4e259b1f8b01aeac9fa377318096cdcd5ee86f72d431840a6cadaa47',
 'published_after_sha256':'5af39b4dbc42bc7956e59fc17146a085bdfb313d0f8d90d17e211a863b84752d',
}

def git_output(*args):
 try:return subprocess.check_output(['git',*args],cwd=ROOT,stderr=subprocess.PIPE)
 except subprocess.CalledProcessError as exc:raise AssertionError('unresolvable git object: '+' '.join(args)) from exc
def pinned(path):return json.loads(git_output('show',SCOPE['baseline_ref']+':'+path))
def normalize_event_newlines(raw):
 """Only uniform LF or uniform CRLF is equivalent; preserve every other byte."""
 if b'\r' in raw:
  remainder=raw.replace(b'\r\n',b'')
  assert b'\r' not in remainder and b'\n' not in remainder,'invalid or mixed event newlines'
  raw=raw.replace(b'\r\n',b'\n')
 assert raw and raw.endswith(b'\n'),'invalid event final newline'
 assert all(raw[:-1].split(b'\n')),'invalid blank event line'
 return raw
def event_lines_rows(raw):
 normalized=normalize_event_newlines(raw);lines=normalized.splitlines(keepends=True)
 try:rows=[json.loads(line) for line in lines]
 except (json.JSONDecodeError,UnicodeDecodeError) as exc:raise AssertionError('invalid event JSONL') from exc
 return normalized,lines,rows
def encode(rows):return (''.join(json.dumps(row,sort_keys=True,separators=(',',':'),ensure_ascii=False)+'\n' for row in rows)).encode('utf-8')
def approved_event_bytes():return git_output('show',SCOPE['events_source_commit']+':'+EVENTS_PATH)
def checkpoint_event_bytes(checkpoint=CHECKPOINT):return git_output('show',checkpoint['source_commit']+':'+EVENTS_PATH)
def verify_event_bytes(raw):
 normalized=normalize_event_newlines(raw)
 assert hashlib.sha256(normalized).hexdigest()==SCOPE['events_sha256'],'unapproved historical event content'
 return normalized
def verify_current_event_bytes(raw,checkpoint=CHECKPOINT):
 normalized,lines,rows=event_lines_rows(raw)
 assert hashlib.sha256(normalized).hexdigest()==checkpoint['full_events_sha256'],'unapproved current event content'
 assert len(rows)==checkpoint['full_event_count'],'unexpected current event count'
 ids=[row['event_id'] for row in rows];keys=[row['dedupe_key'] for row in rows]
 assert len(set(ids))==len(ids),'duplicate event_id'
 assert len(set(keys))==len(keys),'duplicate dedupe_key'
 return normalized,lines,rows
def verify_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 assert ARGON_EXTENSION['canonical_source_commit']=='19ee35964833714b7891453ad1cb55adcf86a56c','unexpected Argon canonical source'
 assert ARGON_EXTENSION['base_checkpoint_source_commit']==CHECKPOINT['source_commit'],'unexpected Argon base checkpoint'
 assert hashlib.sha256(normalized).hexdigest()==ARGON_EXTENSION['full_events_sha256'],'unapproved release event content'
 assert len(rows)==ARGON_EXTENSION['full_event_count'],'unexpected release event count'
 ids=[row['event_id'] for row in rows];keys=[row['dedupe_key'] for row in rows]
 assert len(set(ids))==len(ids),'duplicate event_id'
 assert len(set(keys))==len(keys),'duplicate dedupe_key'
 appended_ids=ARGON_EXTENSION['appended_event_ids'];appended_keys=ARGON_EXTENSION['appended_dedupe_keys'];id_set=set(appended_ids)
 assert len(appended_ids)==len(id_set)==ARGON_EXTENSION['appended_event_count']==1
 assert len(appended_keys)==len(set(appended_keys))==ARGON_EXTENSION['appended_event_count']
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 rebuilt=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set)
 historical=checkpoint_event_bytes(CHECKPOINT);verify_current_event_bytes(historical,CHECKPOINT)
 assert rebuilt==historical,'historical checkpoint bytes or order changed'
 assert [row['event_id'] for _,row in appended]==appended_ids,'unexpected Argon event ID'
 assert [row['dedupe_key'] for _,row in appended]==appended_keys,'unexpected Argon dedupe key'
 assert len(rows)==ARGON_EXTENSION['base_event_count']+ARGON_EXTENSION['appended_event_count']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ARGON_EXTENSION['appended_events_sha256']
 row=appended[0][1]
 assert row['provider_id']=='google-gemini' and row['model_id']=='gemini-4-argon'
 assert row['change_type']=='model_added' and row['old_status'] is None and row['new_status']=='active'
 assert row['old_prices']=={'cached_input':None,'input':None,'output':None}
 assert row['new_prices']=={'cached_input':0.1,'input':2,'output':10}
 assert row['source_snapshot_before']=='data/snapshots/2026-10-13/prices.json'
 assert row['source_snapshot_after']=='data/snapshots/2026-10-14/prices.json'
 assert row['official_source_url']=='https://ai.google.dev/gemini-api/docs/pricing'
 return normalized,lines,rows
def verify_mistral_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 assert MISTRAL_EXTENSION['base_release']=='argon_event_extension','unexpected Mistral base release'
 assert hashlib.sha256(normalized).hexdigest()==MISTRAL_EXTENSION['full_events_sha256'],'unapproved Mistral release event content'
 assert len(rows)==MISTRAL_EXTENSION['full_event_count'],'unexpected Mistral release event count'
 ids=[row['event_id'] for row in rows];keys=[row['dedupe_key'] for row in rows]
 assert len(set(ids))==len(ids),'duplicate event_id'
 assert len(set(keys))==len(keys),'duplicate dedupe_key'
 appended_ids=MISTRAL_EXTENSION['appended_event_ids'];appended_keys=MISTRAL_EXTENSION['appended_dedupe_keys'];id_set=set(appended_ids)
 assert len(appended_ids)==len(id_set)==MISTRAL_EXTENSION['appended_event_count']==1
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 rebuilt=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set)
 verify_release_event_bytes(rebuilt)
 assert [row['event_id'] for _,row in appended]==appended_ids,'unexpected Mistral event ID'
 assert [row['dedupe_key'] for _,row in appended]==appended_keys,'unexpected Mistral dedupe key'
 assert len(rows)==MISTRAL_EXTENSION['base_event_count']+MISTRAL_EXTENSION['appended_event_count']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==MISTRAL_EXTENSION['appended_events_sha256']
 row=appended[0][1]
 assert row['provider_id']=='mistral-ai' and row['model_id']=='mistral-large-4'
 assert row['change_type']=='price_update' and row['date_basis']=='first_observed' and row['effective_from'] is None
 assert row['old_prices']=={'cached_input':0.07,'input':0.68,'output':2.09}
 assert row['new_prices']=={'cached_input':0.14,'input':1.36,'output':4.18}
 assert row['source_snapshot_before']=='data/snapshots/2026-10-18/prices.json'
 assert row['source_snapshot_after']=='data/snapshots/2026-10-21/prices.json'
 assert row['official_source_url']=='https://docs.mistral.ai/models/mistral-large-4-0'
 return normalized,lines,rows
def verify_tts_cache_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 assert TTS_CACHE_EXTENSION['base_release']=='mistral_large_4_standard_extension','unexpected TTS cache base release'
 assert hashlib.sha256(normalized).hexdigest()==TTS_CACHE_EXTENSION['full_events_sha256'],'unapproved TTS cache release event content'
 assert len(rows)==TTS_CACHE_EXTENSION['full_event_count'],'unexpected TTS cache release event count'
 ids=[row['event_id'] for row in rows];keys=[row['dedupe_key'] for row in rows]
 assert len(set(ids))==len(ids),'duplicate event_id'
 assert len(set(keys))==len(keys),'duplicate dedupe_key'
 appended_ids=TTS_CACHE_EXTENSION['appended_event_ids'];appended_keys=TTS_CACHE_EXTENSION['appended_dedupe_keys'];id_set=set(appended_ids)
 assert len(appended_ids)==len(id_set)==TTS_CACHE_EXTENSION['appended_event_count']==2
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 rebuilt=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set)
 verify_mistral_release_event_bytes(rebuilt)
 assert [row['event_id'] for _,row in appended]==appended_ids,'unexpected TTS cache event ID'
 assert [row['dedupe_key'] for _,row in appended]==appended_keys,'unexpected TTS cache dedupe key'
 assert len(rows)==TTS_CACHE_EXTENSION['base_event_count']+TTS_CACHE_EXTENSION['appended_event_count']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==TTS_CACHE_EXTENSION['appended_events_sha256']
 for _,row in appended:
  assert row['provider_id']=='google-gemini' and row['provider_id']+'/'+row['model_id'] in TTS_CACHE_EXTENSION['identities']
  assert row['change_type']=='cached_price_removed' and row['date_basis']=='first_observed' and row['effective_from'] is None
  assert row['old_prices']=={'cached_input':0.125,'input':0.5,'output':None}
  assert row['new_prices']=={'cached_input':None,'input':0.5,'output':None}
  assert row['source_snapshot_before']=='data/snapshots/2026-10-25/prices.json'
  assert row['source_snapshot_after']=='data/snapshots/2026-10-25-2/prices.json'
  assert row['official_source_url']=='https://ai.google.dev/gemini-api/docs/pricing'
 return normalized,lines,rows
def verify_backfill_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 assert BACKFILL_EXTENSION['base_release']=='gemini_38_tts_cache_removal_extension','unexpected backfill base release'
 assert hashlib.sha256(normalized).hexdigest()==BACKFILL_EXTENSION['full_events_sha256'],'unapproved backfill release event content'
 assert len(rows)==BACKFILL_EXTENSION['full_event_count'],'unexpected backfill release event count'
 ids=[row['event_id'] for row in rows];keys=[row['dedupe_key'] for row in rows]
 assert len(set(ids))==len(ids),'duplicate event_id'
 assert len(set(keys))==len(keys),'duplicate dedupe_key'
 appended_ids=BACKFILL_EXTENSION['appended_event_ids'];appended_keys=BACKFILL_EXTENSION['appended_dedupe_keys'];id_set=set(appended_ids)
 assert len(appended_ids)==len(id_set)==BACKFILL_EXTENSION['appended_event_count']==9
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 rebuilt=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set)
 verify_tts_cache_release_event_bytes(rebuilt)
 assert [row['event_id'] for _,row in appended]==appended_ids,'unexpected backfill event ID'
 assert [row['dedupe_key'] for _,row in appended]==appended_keys,'unexpected backfill dedupe key'
 assert len(rows)==BACKFILL_EXTENSION['base_event_count']+BACKFILL_EXTENSION['appended_event_count']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==BACKFILL_EXTENSION['appended_events_sha256']
 for _,row in appended:
  identity=row['provider_id']+'/'+row['model_id']
  assert identity in BACKFILL_EXTENSION['identities'],identity
  assert row['change_type']=='model_added' and row['old_status'] is None and row['new_status'] in {'active','preview'}
  assert row['old_prices']=={'cached_input':None,'input':None,'output':None},identity
  assert [row['source_snapshot_before'],row['source_snapshot_after']]==BACKFILL_EXTENSION['source_snapshots'][identity]
 return normalized,lines,rows
def verify_kimi_k2_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 assert KIMI_K2_EXTENSION['base_release']=='model_added_backfill_extension','unexpected Kimi K2 base release'
 assert hashlib.sha256(normalized).hexdigest()==KIMI_K2_EXTENSION['full_events_sha256'],'unapproved Kimi K2 release event content'
 assert len(rows)==KIMI_K2_EXTENSION['full_event_count'],'unexpected Kimi K2 release event count'
 ids=[row['event_id'] for row in rows];keys=[row['dedupe_key'] for row in rows]
 assert len(set(ids))==len(ids),'duplicate event_id'
 assert len(set(keys))==len(keys),'duplicate dedupe_key'
 appended_ids=KIMI_K2_EXTENSION['appended_event_ids'];appended_keys=KIMI_K2_EXTENSION['appended_dedupe_keys'];id_set=set(appended_ids)
 assert len(appended_ids)==len(id_set)==KIMI_K2_EXTENSION['appended_event_count']==2
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 rebuilt=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set)
 verify_backfill_release_event_bytes(rebuilt)
 assert [row['event_id'] for _,row in appended]==appended_ids,'unexpected Kimi K2 event ID'
 assert [row['dedupe_key'] for _,row in appended]==appended_keys,'unexpected Kimi K2 dedupe key'
 assert len(rows)==KIMI_K2_EXTENSION['base_event_count']+KIMI_K2_EXTENSION['appended_event_count']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==KIMI_K2_EXTENSION['appended_events_sha256']
 for _,row in appended:
  assert row['provider_id']+'/'+row['model_id'] in KIMI_K2_EXTENSION['identities']
  assert row['change_type']=='lifecycle_update' and row['old_status']=='active' and row['new_status']=='deprecated'
  assert row['old_prices']==row['new_prices'] and row['effective_from'] is None and row['date_basis']=='first_observed'
  assert row['old_lifecycle'] is None and row['new_lifecycle'] is None
  assert row['verified_at']>=row['detected_at']=='2026-10-29'
  assert [row['source_snapshot_before'],row['source_snapshot_after']]==KIMI_K2_EXTENSION['source_snapshots']
 return normalized,lines,rows
def verify_mistral_list_cut_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 assert MISTRAL_LIST_CUT_EXTENSION['base_release']=='kimi_k2_lifecycle_extension','unexpected Mistral list cut base release'
 assert hashlib.sha256(normalized).hexdigest()==MISTRAL_LIST_CUT_EXTENSION['full_events_sha256'],'unapproved Mistral list cut release event content'
 assert len(rows)==MISTRAL_LIST_CUT_EXTENSION['full_event_count'],'unexpected Mistral list cut release event count'
 ids=[row['event_id'] for row in rows];keys=[row['dedupe_key'] for row in rows]
 assert len(set(ids))==len(ids),'duplicate event_id'
 assert len(set(keys))==len(keys),'duplicate dedupe_key'
 appended_ids=MISTRAL_LIST_CUT_EXTENSION['appended_event_ids'];appended_keys=MISTRAL_LIST_CUT_EXTENSION['appended_dedupe_keys'];id_set=set(appended_ids)
 assert len(appended_ids)==len(id_set)==MISTRAL_LIST_CUT_EXTENSION['appended_event_count']==1
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 rebuilt=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set)
 verify_kimi_k2_release_event_bytes(rebuilt)
 assert [row['event_id'] for _,row in appended]==appended_ids,'unexpected Mistral list cut event ID'
 assert [row['dedupe_key'] for _,row in appended]==appended_keys,'unexpected Mistral list cut dedupe key'
 assert len(rows)==MISTRAL_LIST_CUT_EXTENSION['base_event_count']+MISTRAL_LIST_CUT_EXTENSION['appended_event_count']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==MISTRAL_LIST_CUT_EXTENSION['appended_events_sha256']
 row=appended[0][1]
 assert row['provider_id']=='mistral-ai' and row['model_id']=='mistral-large-4'
 assert row['change_type']=='price_update' and row['date_basis']=='first_observed' and row['effective_from'] is None
 assert row['old_prices']=={'cached_input':0.14,'input':1.36,'output':4.18}
 assert row['new_prices']=={'cached_input':0.07,'input':0.7,'output':2.1}
 assert [row['source_snapshot_before'],row['source_snapshot_after']]==MISTRAL_LIST_CUT_EXTENSION['source_snapshots']
 assert row['official_source_url']=='https://docs.mistral.ai/models/mistral-large-4-0'
 return normalized,lines,rows
def verify_grok_quality_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 assert GROK_QUALITY_EXTENSION['base_release']=='mistral_large_4_list_cut_extension','unexpected Grok quality base release'
 assert hashlib.sha256(normalized).hexdigest()==GROK_QUALITY_EXTENSION['full_events_sha256'],'unapproved Grok quality release event content'
 assert len(rows)==GROK_QUALITY_EXTENSION['full_event_count'],'unexpected Grok quality release event count'
 ids=[row['event_id'] for row in rows];keys=[row['dedupe_key'] for row in rows]
 assert len(set(ids))==len(ids),'duplicate event_id'
 assert len(set(keys))==len(keys),'duplicate dedupe_key'
 appended_ids=GROK_QUALITY_EXTENSION['appended_event_ids'];appended_keys=GROK_QUALITY_EXTENSION['appended_dedupe_keys'];id_set=set(appended_ids)
 assert len(appended_ids)==len(id_set)==GROK_QUALITY_EXTENSION['appended_event_count']==1
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 rebuilt=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set)
 verify_mistral_list_cut_release_event_bytes(rebuilt)
 assert [row['event_id'] for _,row in appended]==appended_ids,'unexpected Grok quality event ID'
 assert [row['dedupe_key'] for _,row in appended]==appended_keys,'unexpected Grok quality dedupe key'
 assert len(rows)==GROK_QUALITY_EXTENSION['base_event_count']+GROK_QUALITY_EXTENSION['appended_event_count']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==GROK_QUALITY_EXTENSION['appended_events_sha256']
 row=appended[0][1]
 assert row['provider_id']=='xai' and row['model_id']=='grok-imagine-image-quality'
 assert row['change_type']=='lifecycle_update' and row['old_status']=='deprecated' and row['new_status']=='retired'
 assert row['old_prices']==row['new_prices'] and row['old_lifecycle']==row['new_lifecycle']
 assert row['effective_from']=='2026-11-02' and row['new_lifecycle']['retirement_date']=='2026-11-02'
 assert row['verified_at']>=row['detected_at']=='2026-11-02'
 assert [row['source_snapshot_before'],row['source_snapshot_after']]==GROK_QUALITY_EXTENSION['source_snapshots']
 return normalized,lines,rows
def verify_gemini_25_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 assert GEMINI_25_EXTENSION['base_release']=='grok_imagine_quality_retirement_extension','unexpected Gemini 2.5 base release'
 assert hashlib.sha256(normalized).hexdigest()==GEMINI_25_EXTENSION['full_events_sha256'],'unapproved Gemini 2.5 release event content'
 assert len(rows)==GEMINI_25_EXTENSION['full_event_count'],'unexpected Gemini 2.5 release event count'
 ids=[row['event_id'] for row in rows];keys=[row['dedupe_key'] for row in rows]
 assert len(set(ids))==len(ids),'duplicate event_id'
 assert len(set(keys))==len(keys),'duplicate dedupe_key'
 appended_ids=GEMINI_25_EXTENSION['appended_event_ids'];appended_keys=GEMINI_25_EXTENSION['appended_dedupe_keys'];id_set=set(appended_ids)
 assert len(appended_ids)==len(id_set)==GEMINI_25_EXTENSION['appended_event_count']==2
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 rebuilt=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set)
 verify_grok_quality_release_event_bytes(rebuilt)
 assert [row['event_id'] for _,row in appended]==appended_ids,'unexpected Gemini 2.5 event ID'
 assert [row['dedupe_key'] for _,row in appended]==appended_keys,'unexpected Gemini 2.5 dedupe key'
 assert len(rows)==GEMINI_25_EXTENSION['base_event_count']+GEMINI_25_EXTENSION['appended_event_count']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==GEMINI_25_EXTENSION['appended_events_sha256']
 targets={'gemini-2.5-flash':'gemini-3.5-flash-lite','gemini-2.5-pro':'gemini-3.8-flash'}
 for _,row in appended:
  assert row['provider_id']=='google-gemini' and row['model_id'] in targets
  target=targets[row['model_id']]
  assert row['change_type']=='lifecycle_update' and row['old_status']=='active' and row['new_status']=='deprecated'
  assert row['old_prices']==row['new_prices'] and row['old_lifecycle'] is None
  assert row['new_lifecycle']['retirement_date']=='2026-12-01' and row['new_lifecycle']['replacement_model_id']==target
  assert 'deprecation_date' not in row['new_lifecycle']
  transition=row['new_lifecycle']['scheduled_transition']
  assert transition['effective_from']=='2026-12-01' and transition['billing_source']=='redirect_target'
  assert transition['redirect_target_model_id']==transition['billing_model_id']==target
  assert row['effective_from']=='2026-12-01' and row['date_basis']=='provider_announced'
  assert row['official_source_url']=='https://ai.google.dev/gemini-api/docs/deprecations'
  assert row['verified_at']>=row['detected_at']=='2026-11-03'
  assert [row['source_snapshot_before'],row['source_snapshot_after']]==GEMINI_25_EXTENSION['source_snapshots']
 return normalized,lines,rows
def verify_p3_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 assert P3_EXTENSION['base_release']=='gemini_25_shutdown_redirect_extension','unexpected p3 base release'
 assert hashlib.sha256(normalized).hexdigest()==P3_EXTENSION['full_events_sha256'],'unapproved p3 release event content'
 assert len(rows)==P3_EXTENSION['full_event_count'],'unexpected p3 release event count'
 ids=[row['event_id'] for row in rows];keys=[row['dedupe_key'] for row in rows]
 assert len(set(ids))==len(ids),'duplicate event_id'
 assert len(set(keys))==len(keys),'duplicate dedupe_key'
 appended_ids=P3_EXTENSION['appended_event_ids'];appended_keys=P3_EXTENSION['appended_dedupe_keys'];id_set=set(appended_ids)
 assert len(appended_ids)==len(id_set)==P3_EXTENSION['appended_event_count']==11
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 rebuilt=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set)
 verify_gemini_25_release_event_bytes(rebuilt)
 assert [row['event_id'] for _,row in appended]==appended_ids,'unexpected p3 event ID'
 assert [row['dedupe_key'] for _,row in appended]==appended_keys,'unexpected p3 dedupe key'
 assert len(rows)==P3_EXTENSION['base_event_count']+P3_EXTENSION['appended_event_count']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==P3_EXTENSION['appended_events_sha256']
 for _,row in appended:
  identity=row['provider_id']+'/'+row['model_id']
  assert identity in P3_EXTENSION['identities'],identity
  assert row['provider_id'] in {'perplexity','amazon-nova','zhipu-ai'},identity
  assert row['change_type']=='model_added' and row['old_status'] is None and row['new_status']=='active'
  assert row['old_prices']=={'cached_input':None,'input':None,'output':None},identity
  assert row['date_basis']=='first_observed' and row['detected_at']=='2026-11-04'
  assert [row['source_snapshot_before'],row['source_snapshot_after']]==P3_EXTENSION['source_snapshots']
 return normalized,lines,rows
def verify_scheduled_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 assert SCHEDULED_EXTENSION['base_release']=='p3_providers_model_added_extension','unexpected scheduled base release'
 assert hashlib.sha256(normalized).hexdigest()==SCHEDULED_EXTENSION['full_events_sha256'],'unapproved scheduled release event content'
 assert len(rows)==SCHEDULED_EXTENSION['full_event_count'],'unexpected scheduled release event count'
 ids=[row['event_id'] for row in rows];keys=[row['dedupe_key'] for row in rows]
 assert len(set(ids))==len(ids),'duplicate event_id'
 assert len(set(keys))==len(keys),'duplicate dedupe_key'
 appended_ids=SCHEDULED_EXTENSION['appended_event_ids'];appended_keys=SCHEDULED_EXTENSION['appended_dedupe_keys'];id_set=set(appended_ids)
 assert len(appended_ids)==len(id_set)==SCHEDULED_EXTENSION['appended_event_count']==3
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 rebuilt=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set)
 verify_p3_release_event_bytes(rebuilt)
 assert [row['event_id'] for _,row in appended]==appended_ids,'unexpected scheduled event ID'
 assert [row['dedupe_key'] for _,row in appended]==appended_keys,'unexpected scheduled dedupe key'
 assert len(rows)==SCHEDULED_EXTENSION['base_event_count']+SCHEDULED_EXTENSION['appended_event_count']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==SCHEDULED_EXTENSION['appended_events_sha256']
 for _,row in appended:
  identity=row['provider_id']+'/'+row['model_id']
  assert identity in SCHEDULED_EXTENSION['identities'],identity
  assert row['change_type']=='scheduled_price_change' and row['date_basis']=='provider_announced'
  assert row['effective_from']==SCHEDULED_EXTENSION['effective_dates'][identity],identity
  assert row['effective_from']>row['detected_at'] and row['verified_at']>=row['detected_at']
  assert row['official_source_url']=='https://ai.google.dev/gemini-api/docs/pricing'
  assert all(row['new_prices'][k]==2*row['old_prices'][k] for k in ('input','cached_input','output')),identity
 return normalized,lines,rows
def verify_rosalind_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=ROSALIND_EXTENSION
 assert ext['base_release']=='scheduled_price_change_backfill_extension','unexpected Rosalind base release'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved Rosalind release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']==71
 id_set=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 verify_scheduled_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set))
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 for _,row in appended:
  assert row['provider_id']+'/'+row['model_id'] in ext['identities']
  assert row['change_type']=='model_added' and row['old_status'] is None and row['new_status']=='active'
  assert row['date_basis']=='provider_announced' and row['effective_from']=='2026-10-30'
  assert row['new_prices']=={'cached_input':1.5,'input':15,'output':75}
 return normalized,lines,rows
def verify_legacy_lifecycle_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=LEGACY_LIFECYCLE_EXTENSION
 assert ext['base_release']=='gpt_6_rosalind_model_added_extension','unexpected legacy lifecycle base release'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved legacy lifecycle release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']==76
 id_set=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 verify_rosalind_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set))
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 for _,row in appended:
  identity=row['provider_id']+'/'+row['model_id']
  assert identity in ext['identities'],identity
  assert row['change_type']=='lifecycle_update' and row['new_status']==ext['new_statuses'][identity],identity
  assert row['date_basis']=='provider_announced' and row['official_source_url']=='https://developers.openai.com/api/docs/deprecations'
 return normalized,lines,rows
def verify_cyber_55_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=CYBER_55_EXTENSION
 assert ext['base_release']=='openai_legacy_lifecycle_extension','unexpected GPT-5.5 Cyber base release'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved GPT-5.5 Cyber release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']==77
 id_set=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 verify_legacy_lifecycle_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set))
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 for _,row in appended:
  identity=row['provider_id']+'/'+row['model_id']
  assert identity in ext['identities'],identity
  assert row['change_type']=='lifecycle_update' and row['new_status']==ext['new_statuses'][identity],identity
  assert row['date_basis']=='provider_announced' and row['official_source_url']=='https://developers.openai.com/api/docs/deprecations'
  assert row['new_lifecycle']=={'deprecation_date':'2026-11-05','retirement_date':'2027-02-01'}
  assert row['new_prices']=={'cached_input':None,'input':None,'output':None}
 return normalized,lines,rows
def verify_cyber_models_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=CYBER_MODELS_EXTENSION
 assert ext['base_release']=='gpt_5_5_cyber_lifecycle_extension','unexpected cyber models base release'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved cyber models release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']==79
 id_set=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 verify_cyber_55_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set))
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 for _,row in appended:
  identity=row['provider_id']+'/'+row['model_id']
  assert identity in ext['identities'],identity
  assert row['change_type']=='model_added' and row['old_status'] is None and row['new_status']=='active',identity
  assert row['date_basis']=='provider_announced' and row['effective_from']==ext['effective_dates'][identity],identity
  assert row['new_prices']==ext['new_prices'][identity],identity
 return normalized,lines,rows
def verify_omni_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=OMNI_EXTENSION
 assert ext['base_release']=='openai_cyber_models_added_extension','unexpected Gemini Omni base release'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved Gemini Omni release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']==81
 id_set=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 verify_cyber_models_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set))
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 for _,row in appended:
  identity=row['provider_id']+'/'+row['model_id']
  assert identity in ext['identities'],identity
  assert row['change_type']=='model_added' and row['old_status'] is None and row['new_status']==ext['new_statuses'][identity],identity
  assert row['date_basis']=='provider_announced' and row['effective_from']==ext['effective_dates'][identity],identity
  assert row['new_prices']==ext['new_prices'][identity],identity
 return normalized,lines,rows
def verify_minimax_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=MINIMAX_EXTENSION
 assert ext['base_release']=='gemini_omni_models_added_extension','unexpected MiniMax base release'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved MiniMax release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']==83
 id_set=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 verify_omni_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set))
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 for _,row in appended:
  identity=row['provider_id']+'/'+row['model_id']
  assert identity in ext['identities'],identity
  assert row['change_type']=='model_added' and row['old_status'] is None and row['new_status']==ext['new_statuses'][identity],identity
  assert row['date_basis']=='provider_announced' and row['effective_from']==ext['effective_dates'][identity],identity
  assert row['new_prices']==ext['new_prices'][identity],identity
 return normalized,lines,rows
def verify_fable_52_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=FABLE_52_EXTENSION
 assert ext['base_release']=='minimax_models_added_extension','unexpected Fable 5.2 base release'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved Fable 5.2 release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']==85
 id_set=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 verify_minimax_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set))
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 for _,row in appended:
  identity=row['provider_id']+'/'+row['model_id']
  assert identity in ext['identities'],identity
  assert row['change_type']=='model_added' and row['old_status'] is None and row['new_status']==ext['new_statuses'][identity],identity
  assert row['date_basis']=='provider_announced' and row['effective_from']==ext['effective_dates'][identity],identity
  assert row['new_prices']==ext['new_prices'][identity],identity
 return normalized,lines,rows
def verify_nova_sonic_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=NOVA_SONIC_EXTENSION
 assert ext['base_release']=='claude_fable_mythos_5_2_models_added_extension','unexpected Nova Sonic base release'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved Nova Sonic release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']==87
 id_set=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 verify_fable_52_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set))
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 for _,row in appended:
  identity=row['provider_id']+'/'+row['model_id']
  assert identity in ext['identities'],identity
  assert row['change_type']=='model_added' and row['old_status'] is None and row['new_status']==ext['new_statuses'][identity],identity
  assert row['date_basis']=='provider_announced' and row['effective_from']==ext['effective_dates'][identity],identity
  assert row['new_prices']==ext['new_prices'][identity],identity
 return normalized,lines,rows
def verify_gemini_1113_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=GEMINI_1113_EXTENSION
 assert ext['base_release']=='nova_sonic_models_added_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved Gemini release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']
 ids=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 _,_,base=verify_nova_sonic_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 return normalized,lines,rows
def verify_h3_image_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=H3_IMAGE_EXTENSION
 assert ext['base_release']=='gemini_2026_11_13_event_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved H3 Image release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']
 ids=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 _,_,base=verify_gemini_1113_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 return normalized,lines,rows
def verify_muse_ember_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=MUSE_EMBER_EXTENSION
 assert ext['base_release']=='minimax_h3_image_models_added_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved Muse Ember release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']
 ids=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 _,_,base=verify_h3_image_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 return normalized,lines,rows
def verify_gpt_62_qwen4_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=GPT_62_QWEN4_EXTENSION
 assert ext['base_release']=='muse_ember_models_added_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved GPT-6.2 and Qwen4 Max release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']
 ids=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 _,_,base=verify_muse_ember_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 return normalized,lines,rows
def verify_gemini_4_neon_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=NEON_EXTENSION
 assert ext['base_release']=='gpt_6_2_qwen4_max_models_added_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved Gemini 4 Neon release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']
 ids=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 _,_,base=verify_gpt_62_qwen4_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 return normalized,lines,rows
def verify_genie_4_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=GENIE_EXTENSION
 assert ext['base_release']=='gemini_4_neon_model_added_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved Genie 4 release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']
 ids=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 _,_,base=verify_gemini_4_neon_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 return normalized,lines,rows
def verify_gemini_1201_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=GEMINI_1201_PRICE_EXTENSION
 assert ext['base_release']=='genie_4_model_added_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved 2026-12-01 release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']
 ids=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 _,_,base=verify_genie_4_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 for _,row in appended:
  assert row['provider_id']=='google-gemini' and row['model_id'] in {'gemini-4-argon','gemini-4-carbon'}
  assert row['change_type']=='price_update' and row['date_basis']=='provider_announced'
  assert row['effective_from']==row['detected_at']=='2026-12-01'
  assert row['old_prices']=={'input':2,'cached_input':0.1,'output':10}
  assert row['new_prices']=={'input':4,'cached_input':0.2,'output':20}
 return normalized,lines,rows
def verify_openai_price_1202_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=OPENAI_PRICE_1202_EXTENSION
 assert ext['base_release']=='gemini_4_argon_carbon_2026_12_01_price_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256'],'unapproved 2026-12-02 price release event content'
 assert len(rows)==ext['full_event_count']==ext['base_event_count']+ext['appended_event_count']
 ids=set(ext['appended_event_ids'])
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 _,_,base=verify_gemini_1201_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 assert [row['event_id'] for _,row in appended]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in appended]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==ext['appended_events_sha256']
 expected={'gpt-5.6-sol':({'input':4,'cached_input':0.4,'output':20},{'input':5,'cached_input':0.5,'output':30}),
  'gpt-6-rosalind':({'input':15,'cached_input':1.5,'output':75},{'input':10,'cached_input':1,'output':50})}
 assert {row['model_id'] for _,row in appended}==set(expected)
 for _,row in appended:
  assert row['provider_id']=='openai' and row['change_type']=='price_update' and row['date_basis']=='first_observed'
  assert row['detected_at']=='2026-12-02' and row['effective_from'] is None
  assert (row['old_prices'],row['new_prices'])==expected[row['model_id']]
 return normalized,lines,rows

def verify_glm54_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=SCOPE['glm_54_model_added_extension']
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256']
 event_ids=set(ext['appended_event_ids'])
 added=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in event_ids]
 assert len(added)==2
 assert [row['event_id'] for _,row in added]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in added]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in added)).hexdigest()==ext['appended_events_sha256']
 by_identity={(row['provider_id'],row['model_id'],row['change_type']):row for _,row in added}
 glm=by_identity['zhipu-ai','glm-5.4','model_added']
 assert glm['effective_from'] is None and glm['date_basis']=='first_observed'
 assert glm['new_prices']=={'input':1.4,'cached_input':0.26,'output':4.4}
 omni=by_identity['google-gemini','gemini-omni-1.1-flash','lifecycle_update']
 assert (omni['old_status'],omni['new_status'],omni['effective_from'])==('deprecated','retired','2026-12-03')
 assert omni['old_prices']==omni['new_prices']
 assert omni['new_lifecycle']['scheduled_transition']['billing_model_id']=='gemini-omni-1.2-flash'
 base=verify_openai_price_1202_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in event_ids))
 assert len(base[2])==ext['base_event_count']
 return normalized,lines,rows
def verify_coverage_audit_20261207_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=COVERAGE_AUDIT_EXTENSION
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256']
 event_ids=set(ext['appended_event_ids'])
 added=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in event_ids]
 assert len(added)==4
 assert [row['event_id'] for _,row in added]==ext['appended_event_ids']
 assert [row['dedupe_key'] for _,row in added]==ext['appended_dedupe_keys']
 assert hashlib.sha256(b''.join(line for line,_ in added)).hexdigest()==ext['appended_events_sha256']
 by_identity={(row['provider_id'],row['model_id'],row['change_type']):row for _,row in added}
 qwen=by_identity['alibaba-qwen','qwen4-35b-a3b','model_added']
 assert qwen['effective_from'] is None and qwen['date_basis']=='first_observed'
 assert qwen['new_prices']=={'input':0.06,'cached_input':0.003,'output':0.36}
 argon=by_identity['google-gemini','gemini-4-argon','lifecycle_update']
 assert (argon['old_status'],argon['new_status'],argon['effective_from'])==('active','deprecated','2026-12-15')
 assert argon['old_prices']==argon['new_prices']=={'input':4,'cached_input':0.2,'output':20}
 assert argon['new_lifecycle']['scheduled_transition']['billing_model_id']=='gemini-4-carbon'
 live=by_identity['google-gemini','gemini-4-live','model_added']
 assert (live['effective_from'],live['date_basis'])==('2026-12-02','provider_announced')
 assert live['new_prices']=={'input':0.75,'cached_input':None,'output':4.5}
 minimax=by_identity['minimax','minimax-m4','model_added']
 assert (minimax['effective_from'],minimax['date_basis'])==('2026-12-03','provider_announced')
 assert minimax['new_prices']=={'input':0.8,'cached_input':0.05,'output':3.1}
 base=verify_glm54_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in event_ids))
 assert len(base[2])==ext['base_event_count']
 return normalized,lines,rows

def verify_checkpoint(checkpoint=CHECKPOINT,current_raw=None):
 assert re.fullmatch(r'[0-9a-f]{40}',checkpoint['source_commit']),'invalid checkpoint source commit'
 assert re.fullmatch(r'[0-9a-f]{40}',checkpoint['parent_commit']),'invalid checkpoint parent commit'
 parent=git_output('rev-parse',checkpoint['source_commit']+'^').decode().strip()
 assert parent==checkpoint['parent_commit'],'incorrect checkpoint parent'
 files=git_output('diff-tree','--no-commit-id','--name-only','-r',checkpoint['source_commit']).decode().splitlines()
 assert files==[EVENTS_PATH],'checkpoint contains unapproved files'
 blob=checkpoint_event_bytes(checkpoint);assert b'\r' not in blob,'checkpoint Git blob must use LF'
 normalized,lines,rows=verify_current_event_bytes(blob,checkpoint);assert normalized==blob
 historical=verify_event_bytes(approved_event_bytes());assert len(historical.splitlines())==checkpoint['base_event_count']
 ids=checkpoint['appended_event_ids'];keys=checkpoint['appended_dedupe_keys'];id_set=set(ids)
 assert len(ids)==len(id_set)==checkpoint['appended_event_count']
 assert len(keys)==len(set(keys))==checkpoint['appended_event_count']
 appended=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in id_set]
 rebuilt=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in id_set)
 assert rebuilt==historical,'historical event bytes or order changed'
 assert [row['event_id'] for _,row in appended]==ids,'unexpected appended event IDs'
 assert [row['dedupe_key'] for _,row in appended]==keys,'unexpected appended dedupe keys'
 assert len(appended)==checkpoint['appended_event_count']
 assert len(rows)==checkpoint['base_event_count']+checkpoint['appended_event_count']
 assert hashlib.sha256(b''.join(line for line,_ in appended)).hexdigest()==checkpoint['appended_events_sha256']
 expected={'gemini-3.5-flash':('gemini-3.6-flash',ids[0],keys[0]),'gemini-3.7-flash':('gemini-3.8-flash',ids[1],keys[1])}
 assert {row['model_id'] for _,row in appended}==set(expected)
 for _,row in appended:
  successor,event_id,dedupe_key=expected[row['model_id']]
  assert row['event_id']==event_id and row['dedupe_key']==dedupe_key
  assert row['provider_id']=='google-gemini' and row['change_type']=='lifecycle_update'
  assert row['old_status']=='active' and row['new_status']=='deprecated' and row['old_lifecycle'] is None
  assert row['new_lifecycle']=={'deprecation_date':'2026-10-08','replacement_model_id':successor}
  assert 'retirement_date' not in row['new_lifecycle'] and 'shutdown_date' not in row['new_lifecycle']
  assert row['old_prices']==row['new_prices']
  assert row['official_source_url']=='https://ai.google.dev/gemini-api/docs/deprecations'
  assert row['announcement_url']=='https://ai.google.dev/gemini-api/docs/changelog'
  assert row['source_snapshot_before']=='data/snapshots/2026-10-09/prices.json'
  assert row['source_snapshot_after']=='data/snapshots/2026-10-13/prices.json'
 if current_raw is not None:
  current,_,_=verify_current_event_bytes(current_raw,checkpoint)
  assert current==blob,'current events differ from approved checkpoint'
 return blob,rows

def charge_contract_digest(row):
 # Operational dates and eligibility remain covered by the complete row digest.
 components=copy.deepcopy(row['pricingComponents'])
 for component in components:
  for field in ('billingNote','calculationDefault','checkedAt','verifiedAt'):
   component.pop(field,None)
  component['condition'].pop('effectiveUntil',None)
 return digest(components)

def apply_published_projection_1228(test,old,current,approved):
 # Pin the two reviewed releases independently of the working tree.
 releases=SCOPE['published_projection_1228']
 test.assertEqual(digest(releases),'c185100934b9a06c9eab978207662de79c8cc6ce9fb881bca968a40d07b4a597')
 test.assertEqual(releases[0]['release'],releases[1]['base'])
 prior={key(row):digest(row) for row in old}
 prior.update(approved)
 live={key(row):row for row in current}
 test.assertEqual(len(live),len(current))
 for release in releases:
  for identity,expected in release['rows'].items():
   with test.subTest(identity=identity):
    test.assertEqual(prior[identity],expected['before'])
    test.assertEqual(charge_contract_digest(live[identity]),expected['charges'])
    test.assertEqual(digest(live[identity]),expected['after'])
    approved[identity]=expected['after']

def verify_rows(old,current,targets):
 old={key(row):row for row in old};current={key(row):row for row in current}
 assert set(current)==set(old)|set(targets),'unapproved identity universe'
 for id,row in current.items():assert digest(row)==(targets[id] if id in targets else digest(old[id])),'unapproved change: '+id
def key(row):return row.get('canonicalInternalId') or row.get('provider_id','')+'/'+row.get('model_id','')
REVERIFY_TIMESTAMP_FIELDS={'accessed_at','last_verified_at','checked_at','verified_at','checkedAt','verifiedAt'}
def restamp(current,base):
 """Copy base's verification timestamps into current; every other field stays as current has it."""
 if isinstance(current,dict) and isinstance(base,dict):
  return {k:(base.get(k,v) if k in REVERIFY_TIMESTAMP_FIELDS else restamp(v,base.get(k))) for k,v in current.items()}
 if isinstance(current,list) and isinstance(base,list) and len(current)==len(base):
  return [restamp(c,b) for c,b in zip(current,base)]
 return current
def apply_reverify_1105(tc,approved,current,path,rows_of):
 """2026-11-05 re-verification: only the verification timestamps moved."""
 ext=REVERIFY_1105_EXTENSION;base={key(r):r for r in rows_of(json.loads(git_output('show',ext['base_commit']+':'+path)))}
 now={key(r):r for r in current}
 for identity in ext['identities']:
  tc.assertEqual(digest(restamp(now[identity],base[identity])),approved[identity],identity)
  tc.assertEqual(digest(base[identity]),approved[identity],identity)
  approved[identity]=digest(now[identity])
def before_extension_rows(current,path,rows_of,ext):
 """Rows as they stood before an extension that changed a REVERIFY_1105 model's non-timestamp fields."""
 base={key(r):r for r in rows_of(json.loads(git_output('show',ext['base_commit']+':'+path)))}
 return [base[key(r)] if key(r) in ext['identities'] else r for r in current]
def before_sol_list_price(current,path,rows_of):
 """Rows as they stood before the 2026-12-02 GPT-5.6 Sol list-price change, so the 2026-11-05 step still sees a timestamp-only row."""
 return before_extension_rows(before_extension_rows(current,path,rows_of,SPARK_13_CONTRIBUTOR_1217),path,rows_of,SOL_LIST_PRICE_1202)
def apply_extension_digests(tc,approved,current,rows_of,side,ext):
 now={key(r):r for r in current}
 for identity in ext['identities']:
  tc.assertEqual(approved[identity],ext[side+'_before_sha256'][identity],identity)
  tc.assertEqual(digest(now[identity]),ext[side+'_after_sha256'][identity],identity)
  approved[identity]=ext[side+'_after_sha256'][identity]
def apply_sol_list_price_1202(tc,approved,current,path,rows_of,side):
 apply_extension_digests(tc,approved,before_extension_rows(current,path,rows_of,SOL_REVERIFY_1228),rows_of,side,SOL_LIST_PRICE_1202)
def apply_sol_reverify_1228(tc,approved,current,path,rows_of,side):
 apply_extension_digests(tc,approved,current,rows_of,side,SOL_REVERIFY_1228)
def apply_spark_13_contributor_1217(tc,approved,current,path,rows_of,side):
 apply_extension_digests(tc,approved,current,rows_of,side,SPARK_13_CONTRIBUTOR_1217)
def verify_nano_banana_3_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=SCOPE['nano_banana_3_model_added_extension']
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256']
 added=[(line,row) for line,row in zip(lines,rows) if row['event_id']==ext['appended_event_id']]
 assert len(added)==1
 line,row=added[0]
 assert hashlib.sha256(line).hexdigest()==ext['appended_event_sha256']
 assert (row['provider_id'],row['model_id'],row['change_type'])==('google-gemini','gemini-nano-banana-3','model_added')
 assert row['new_prices']=={'input':1.5,'output':7.5,'cached_input':None}
 assert row['effective_from'] is None
 verify_coverage_audit_20261207_event_bytes(b''.join(item for item in lines if item!=line))
 return normalized,lines,rows


def verify_muse_ember_11_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=SCOPE['muse_ember_11_event_extension']
 assert ext['base_release']=='nano_banana_3_model_added_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256']
 ids=ext['appended_event_ids']
 added=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 assert [row['event_id'] for _,row in added]==ids
 assert hashlib.sha256(b''.join(line for line,_ in added)).hexdigest()==ext['appended_events_sha256']
 _,_,base=verify_nano_banana_3_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 assert {(row['provider_id'],row['model_id']) for _,row in added}=={('meta','muse-ember-1.1')}
 by_type={row['change_type']:row for _,row in added}
 assert set(by_type)=={'model_added','scheduled_price_change'}
 assert by_type['model_added']['new_prices']=={'input':0,'cached_input':0,'output':0}
 scheduled=by_type['scheduled_price_change']
 assert scheduled['effective_from']=='2026-12-16T07:59:00Z'
 assert scheduled['new_prices']=={'input':0.07,'cached_input':0.002,'output':0.35}
 return normalized,lines,rows


def verify_gpt_63_astra_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=SCOPE['gpt_63_astra_event_extension']
 assert ext['base_release']=='muse_ember_11_event_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256']
 [added]=[(line,row) for line,row in zip(lines,rows) if row['event_id']==ext['appended_event_id']]
 line,row=added
 assert hashlib.sha256(line).hexdigest()==ext['appended_event_sha256']
 assert (row['provider_id'],row['model_id'],row['change_type'])==('openai','gpt-6.3-astra','model_added')
 assert row['effective_from']=='2026-12-11'
 assert row['new_prices']=={'input':8,'cached_input':0.4,'output':40}
 verify_muse_ember_11_release_event_bytes(b''.join(item for item in lines if item!=line))
 return normalized,lines,rows


def verify_kimi_k32_flash_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=SCOPE['kimi_k32_flash_20261229_event_extension']
 assert ext['base_release']=='gpt_realtime_21_20261223_event_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256']
 [added]=[(line,row) for line,row in zip(lines,rows) if row['event_id']==ext['appended_event_id']]
 line,row=added
 assert hashlib.sha256(line).hexdigest()==ext['appended_event_sha256']
 assert (row['provider_id'],row['model_id'],row['change_type'])==('moonshot-ai','kimi-k3.2-flash','model_added')
 assert row['detected_at']=='2026-12-29'
 assert row['new_prices']=={'input':0.3,'cached_input':0.006,'output':1.2}
 _,_,base=verify_gpt_realtime_21_event_bytes(b''.join(item for item in lines if item!=line))
 assert len(base)==ext['base_event_count']
 return normalized,lines,rows


def verify_gpt_realtime_21_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=SCOPE['gpt_realtime_21_20261223_event_extension']
 assert ext['base_release']=='gpt_live_1_deprecation_20261223_event_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256']
 ids=ext['appended_event_ids']
 added=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 assert [row['event_id'] for _,row in added]==ids
 assert hashlib.sha256(b''.join(line for line,_ in added)).hexdigest()==ext['appended_events_sha256']
 _,_,base=verify_gpt_live_1_deprecation_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 expected={'gpt-realtime-2.1':{'input':4,'cached_input':0.4,'output':24},
           'gpt-realtime-2.1-mini':{'input':0.6,'cached_input':0.06,'output':2.4}}
 assert len(added)==2 and {row['model_id'] for _,row in added}==set(expected)
 for _,event in added:
  assert (event['provider_id'],event['change_type'],event['effective_from'])==('openai','model_added','2026-07-06')
  assert event['new_prices']==expected[event['model_id']]
 return normalized,lines,rows


def verify_gpt_live_1_deprecation_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=SCOPE['gpt_live_1_deprecation_20261223_event_extension']
 assert ext['base_release']=='claude_56_event_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256']
 ids=ext['appended_event_ids']
 added=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 assert [row['event_id'] for _,row in added]==ids
 assert hashlib.sha256(b''.join(line for line,_ in added)).hexdigest()==ext['appended_events_sha256']
 _,_,base=verify_claude_56_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 assert len(added)==1
 event=added[0][1]
 assert (event['provider_id'],event['model_id'],event['change_type'],event['old_status'],event['new_status'],event['effective_from'])==('openai','gpt-live-1','lifecycle_update','active','deprecated','2026-12-01')
 assert event['new_lifecycle']=={'deprecation_date':'2026-12-01','retirement_date':'2027-06-01','replacement_model_id':'gpt-live-1.1'}
 return normalized,lines,rows


def verify_claude_56_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=SCOPE['claude_56_event_extension']
 assert ext['base_release']=='gemini_helium_event_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256']
 ids=ext['appended_event_ids']
 added=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 assert [row['event_id'] for _,row in added]==ids
 assert hashlib.sha256(b''.join(line for line,_ in added)).hexdigest()==ext['appended_events_sha256']
 _,_,base=verify_gemini_helium_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 expected={'claude-opus-5-6':{'input':4,'cached_input':0.2,'output':20},
           'claude-sonnet-5-6':{'input':2,'cached_input':0.1,'output':10}}
 assert len(added)==2 and {row['model_id'] for _,row in added}==set(expected)
 for _,event in added:
  assert (event['provider_id'],event['change_type'],event['effective_from'])==('anthropic','model_added','2026-12-21')
  assert event['new_prices']==expected[event['model_id']]
 return normalized,lines,rows


def verify_gemini_helium_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=SCOPE['gemini_helium_event_extension']
 assert ext['base_release']=='cohere_parse_51_event_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256']
 ids=ext['appended_event_ids']
 added=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 assert [row['event_id'] for _,row in added]==ids
 assert hashlib.sha256(b''.join(line for line,_ in added)).hexdigest()==ext['appended_events_sha256']
 _,_,base=verify_cohere_parse_51_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 (_,event),=added
 assert (event['provider_id'],event['model_id'],event['change_type'])==('google-gemini','gemini-helium','model_added')
 assert event['effective_from']=='2026-12-18'
 assert event['new_prices']=={'input':1.5,'cached_input':0.075,'output':7.5}
 return normalized,lines,rows


def verify_cohere_parse_51_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=SCOPE['cohere_parse_51_event_extension']
 assert ext['base_release']=='mistral_5_20261217_event_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256']
 ids=ext['appended_event_ids']
 added=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 assert [row['event_id'] for _,row in added]==ids
 assert hashlib.sha256(b''.join(line for line,_ in added)).hexdigest()==ext['appended_events_sha256']
 _,_,base=verify_mistral_5_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 (_,event),=added
 assert (event['provider_id'],event['model_id'],event['change_type'])==('cohere','parse-v5.0','lifecycle_update')
 assert event['new_lifecycle']=={'deprecation_date':'2027-02-15','replacement_model_id':'parse-v5.1'}
 assert event['old_status']==event['new_status']=='active'
 assert event['old_prices']==event['new_prices']
 return normalized,lines,rows


def verify_mistral_5_release_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=SCOPE['mistral_5_20261217_event_extension']
 assert ext['base_release']=='minimax_m4_highspeed_20261216_event_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256']
 ids=ext['appended_event_ids']
 added=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 assert [row['event_id'] for _,row in added]==ids
 assert hashlib.sha256(b''.join(line for line,_ in added)).hexdigest()==ext['appended_events_sha256']
 _,_,base=verify_minimax_m4_highspeed_20261216_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 expected={
  'mistral-5-flash': {'input':0.21,'cached_input':0.025,'output':0.60},
  'mistral-5-nano': {'input':0.105,'cached_input':0.0125,'output':0.30},
 }
 assert [row['model_id'] for _,row in added]==list(expected)
 for _,row in added:
  assert (row['provider_id'],row['change_type'],row['new_status'])==('mistral-ai','model_added','preview')
  assert row['effective_from']=='2026-12-17'
  assert row['new_prices']==expected[row['model_id']]
 return normalized,lines,rows


def verify_minimax_m4_highspeed_20261216_event_bytes(raw):
 normalized,lines,rows=event_lines_rows(raw)
 ext=SCOPE['minimax_m4_highspeed_20261216_event_extension']
 assert ext['base_release']=='gpt_63_astra_event_extension'
 assert hashlib.sha256(normalized).hexdigest()==ext['full_events_sha256']
 ids=ext['appended_event_ids']
 added=[(line,row) for line,row in zip(lines,rows) if row['event_id'] in ids]
 assert [row['event_id'] for _,row in added]==ids
 assert hashlib.sha256(b''.join(line for line,_ in added)).hexdigest()==ext['appended_events_sha256']
 _,_,base=verify_gpt_63_astra_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ids))
 assert len(base)==ext['base_event_count']
 by_id={row['event_id']:row for _,row in added}
 ember=by_id['meta:muse-ember-1.1:price_update:a0d67a6c41eb']
 assert (ember['provider_id'],ember['model_id'],ember['change_type'])==('meta','muse-ember-1.1','price_update')
 assert ember['effective_from']=='2026-12-16T07:59:00Z'
 assert ember['old_prices']=={'input':0,'cached_input':0,'output':0}
 assert ember['new_prices']=={'input':0.07,'cached_input':0.002,'output':0.35}
 mm=by_id['minimax:minimax-m4-highspeed:model_added:9189a82bef3f']
 assert (mm['provider_id'],mm['model_id'],mm['change_type'])==('minimax','minimax-m4-highspeed','model_added')
 assert mm['new_prices']=={'input':1.6,'cached_input':0.1,'output':6.2}
 return normalized,lines,rows


class ClosureScopeTests(unittest.TestCase):
 def test_grok_voice_identity_additions_are_exactly_authorized_without_rewriting_baseline(self):
  approved={'xai/grok-voice-2.0','xai/grok-voice-3.0'}
  self.assertTrue(approved <= set(SCOPE['canonical']))
  self.assertTrue(approved <= set(SCOPE['projection']))
  old={key(row) for row in pinned('data/canonical/models.json')}
  self.assertTrue(approved.isdisjoint(old))
 def test_current_canonical_exact_scope_and_negative_mutation(self):
  approval=DEEPSEEK_METADATA_APPROVAL;identity=approval['identity']
  self.assertEqual(git_output('rev-parse',approval['release_source_commit']+'^').decode().strip(),approval['source_commit'])
  self.assertEqual(git_output('rev-parse',approval['release_artifact_commit']+'^').decode().strip(),approval['release_source_commit'])
  changed=git_output('diff-tree','--no-commit-id','--name-only','-r',approval['source_commit']).decode().splitlines()
  self.assertEqual(changed,[approval['changed_file']])
  plan=read(approval['release_plan']);self.assertEqual(plan['dataset_base_sha'],approval['source_commit'])
  self.assertEqual(len(plan['models']),1);released=plan['models'][0]
  self.assertEqual((released['provider_id'],released['model_id'],released['change_type']),('deepseek','deepseek-flash','metadata'))
  self.assertEqual(released['before_sha256'],approval['published_before_sha256'])
  self.assertEqual(released['after_sha256'],approval['published_after_sha256'])
  self.assertEqual(released['old_pricing'],released['new_pricing'])
  old=pinned('data/canonical/models.json');current=read('data/canonical/models.json')
  old_by_id={key(row):row for row in old};current_by_id={key(row):row for row in current}
  old_deepseek=old_by_id[identity];refreshed_deepseek=current_by_id[identity]
  # A later re-verification may only advance the verification timestamps and (2026-11-05)
  # add the official Chinese-public-holiday off-peak rule to the notes; every other fact
  # must still equal the approved metadata release.
  current_deepseek=copy.deepcopy(refreshed_deepseek)
  for field in ('schedule_accessed_at','schedule_verified_at'):
   self.assertGreaterEqual(refreshed_deepseek['time_pricing'][field],old_deepseek['time_pricing'][field])
   current_deepseek['time_pricing'][field]=old_deepseek['time_pricing'][field]
  for field in ('accessed_at','last_verified_at'):
   self.assertGreaterEqual(refreshed_deepseek[field],old_deepseek[field])
   current_deepseek[field]=old_deepseek[field]
  holiday_rule=('Peak hours are 01:00-04:00 and 06:00-10:00 UTC, Monday through Friday, excluding Chinese public holidays; '
   'weekends and Chinese public holidays are off-peak in full.')
  self.assertIn(holiday_rule,refreshed_deepseek['notes'])
  current_deepseek['notes']=refreshed_deepseek['notes'].replace(holiday_rule,'Peak hours are 01:00-04:00 and 06:00-10:00 UTC, Monday through Friday.')
  self.assertEqual(digest(old_deepseek),approval['canonical_before_sha256'])
  self.assertEqual(digest(current_deepseek),approval['canonical_after_sha256'])
  self.assertEqual({name for name in set(old_deepseek)|set(current_deepseek) if old_deepseek.get(name)!=current_deepseek.get(name)},{'notes'})
  self.assertNotIn('-1017',old_deepseek['notes']);self.assertIn('DeepSeek-V4.1-Flash-1017',current_deepseek['notes'])
  self.assertEqual(old_deepseek['pricing'],current_deepseek['pricing']);self.assertEqual(released['new_pricing'],current_deepseek['pricing'])
  self.assertEqual(old_deepseek['official_source_urls'],current_deepseek['official_source_urls'])
  self.assertEqual(current_deepseek['official_source_url'],'https://api-docs.deepseek.com/quick_start/pricing')
  self.assertEqual(current_deepseek['release_evidence']['url'],'https://api-docs.deepseek.com/updates/')
  mistral=MISTRAL_EXTENSION;self.assertEqual(git_output('rev-parse',mistral['canonical_source_commit']+'^').decode().strip(),'2287ffdf92245315781cfa4466d226393d2dc55b')
  self.assertEqual(SCOPE['canonical'][mistral['identity']],mistral['canonical_before_sha256'])
  approved=dict(SCOPE['canonical']);approved[identity]=digest(refreshed_deepseek);approved[mistral['identity']]=mistral['canonical_after_sha256']
  openai=OPENAI_12H_EXTENSION;self.assertEqual(git_output('rev-parse',openai['canonical_source_commit']+'^').decode().strip(),openai['base_commit'])
  for identity_12h in openai['identities']:
   self.assertEqual(SCOPE['canonical'].get(identity_12h,digest(old_by_id.get(identity_12h,{}))),openai['canonical_before_sha256'][identity_12h])
   approved[identity_12h]=openai['canonical_after_sha256'][identity_12h]
  eu=OPENAI_EU_EXTENSION
  for identity_eu in eu['identities']:
   self.assertEqual(approved[identity_eu],eu['canonical_before_sha256'][identity_eu])
   approved[identity_eu]=eu['canonical_after_sha256'][identity_eu]
  list_cut=MISTRAL_LIST_CUT_EXTENSION
  self.assertEqual(approved[mistral['identity']],list_cut['canonical_before_sha256'])
  approved[mistral['identity']]=list_cut['canonical_after_sha256']
  reverify_1123=MISTRAL_REVERIFY_1123;self.assertEqual(approved[mistral['identity']],reverify_1123['canonical_before_sha256']);approved[mistral['identity']]=reverify_1123['canonical_after_sha256']
  reverify_1222=MISTRAL_REVERIFY_1222;self.assertEqual(approved[mistral['identity']],reverify_1222['canonical_before_sha256']);approved[mistral['identity']]=reverify_1222['canonical_after_sha256']
  for identity_g25 in GEMINI_25_EXTENSION['identities']:
   self.assertEqual(approved[identity_g25],GEMINI_25_EXTENSION['canonical_before_sha256'][identity_g25])
   approved[identity_g25]=GEMINI_25_EXTENSION['canonical_after_sha256'][identity_g25]
  retirement=GEMINI_25_RETIREMENT_EXTENSION;self.assertEqual(retirement['base_release'],'gemini_25_shutdown_redirect_extension')
  for identity_retired in retirement['identities']:
   self.assertEqual(approved[identity_retired],retirement['canonical_before_sha256'][identity_retired])
   approved[identity_retired]=retirement['canonical_after_sha256'][identity_retired]
  apply_reverify_1105(self,approved,before_sol_list_price(current,'data/canonical/models.json',lambda d:d),'data/canonical/models.json',lambda d:d)
  apply_sol_list_price_1202(self,approved,current,'data/canonical/models.json',lambda d:d,'canonical')
  apply_sol_reverify_1228(self,approved,current,'data/canonical/models.json',lambda d:d,'canonical')
  apply_spark_13_contributor_1217(self,approved,current,'data/canonical/models.json',lambda d:d,'canonical')
  codestral='mistral-ai/codestral-2508'
  previous=next((digest(r) for r in old if key(r)==codestral),None)
  self.assertEqual(approved.get(codestral,previous),'afd9d7734169f96bc45a35dcbcb55ff8a4054336ca2511b86c4c4f6a3edc2c9f')
  approved[codestral]='2415bdfd1018a488cf1ee8cda8efa13a15c38f0c8486d38d8981016cb52d5bae'
  # Cloud permits only existing active projects. No new quote or binding approval.
  vertex='google-cloud/vertex-gemini-3.6-flash'
  previous=next((digest(r) for r in old if key(r)==vertex),None)
  self.assertEqual(approved.get(vertex,previous),'9b23e2dc7a2b25ca1e55f0a97a1de9d26f86e46ecc3d291e36531a6f6ed99ac0')
  approved[vertex]='3df5b8b09e110c69195f4b75d2733a6cc650541b6612a5a0f4c8ff95af8f5e00'
  idx=next(i for i,row in enumerate(current) if key(row)==codestral)
  for field in ('status', 'price_records', 'last_verified_at', 'notes'):
   changed=current.copy()
   changed[idx]={**current[idx],field:'tampered'}
   with self.assertRaisesRegex(AssertionError,'unapproved change: '+codestral):verify_rows(old,changed,approved)
  idx=next(i for i,row in enumerate(current) if key(row)==vertex)
  for field in ('lifecycle', 'status', 'price_records', 'last_verified_at', 'access_evidence', 'binding_status'):
   changed=current.copy()
   changed[idx]={**current[idx],field:'tampered'}
   with self.assertRaisesRegex(AssertionError,'unapproved change: '+vertex):verify_rows(old,changed,approved)
  verify_rows(old,current,approved)
  mutated=copy.deepcopy(current);next(r for r in mutated if r['model_id']=='gpt-6-sol')['pricing']['input']=999
  with self.assertRaisesRegex(AssertionError,'unapproved change'):verify_rows(old,mutated,approved)
  mutated=copy.deepcopy(current);next(r for r in mutated if key(r)==identity)['pricing']['input']=999
  with self.assertRaisesRegex(AssertionError,'unapproved change: '+identity):verify_rows(old,mutated,approved)
  with self.assertRaisesRegex(AssertionError,'identity universe'):verify_rows(old,current+[{'provider_id':'fake','model_id':'unapproved'}],approved)
 def test_current_projection_exact_scope_and_negative_mutation(self):
  old=pinned('data/pricing-v2-preview/generated/model-pricing.v2.json')['models'];current=read('data/pricing-v2-preview/generated/model-pricing.v2.json')['models']
  mistral=MISTRAL_EXTENSION;self.assertEqual(SCOPE['projection'][mistral['identity']],mistral['projection_before_sha256'])
  approved=dict(SCOPE['projection']);approved[mistral['identity']]=mistral['projection_after_sha256']
  old_projection={key(row):row for row in old}
  for identity_12h in OPENAI_12H_EXTENSION['identities']:
   self.assertEqual(SCOPE['projection'].get(identity_12h,digest(old_projection.get(identity_12h,{}))),OPENAI_12H_EXTENSION['projection_before_sha256'][identity_12h])
   approved[identity_12h]=OPENAI_12H_EXTENSION['projection_after_sha256'][identity_12h]
  for identity_eu in OPENAI_EU_EXTENSION['identities']:
   self.assertEqual(approved[identity_eu],OPENAI_EU_EXTENSION['projection_before_sha256'][identity_eu])
   approved[identity_eu]=OPENAI_EU_EXTENSION['projection_after_sha256'][identity_eu]
  self.assertEqual(approved[mistral['identity']],MISTRAL_LIST_CUT_EXTENSION['projection_before_sha256'])
  approved[mistral['identity']]=MISTRAL_LIST_CUT_EXTENSION['projection_after_sha256']
  reverify_1123=MISTRAL_REVERIFY_1123;self.assertEqual(approved[mistral['identity']],reverify_1123['projection_before_sha256']);approved[mistral['identity']]=reverify_1123['projection_after_sha256']
  reverify_1222=MISTRAL_REVERIFY_1222;self.assertEqual(approved[mistral['identity']],reverify_1222['projection_before_sha256']);approved[mistral['identity']]=reverify_1222['projection_after_sha256']
  for identity_g25 in GEMINI_25_EXTENSION['identities']:
   self.assertEqual(approved[identity_g25],GEMINI_25_EXTENSION['projection_before_sha256'][identity_g25])
   approved[identity_g25]=GEMINI_25_EXTENSION['projection_after_sha256'][identity_g25]
  retirement=GEMINI_25_RETIREMENT_EXTENSION;self.assertEqual(retirement['base_release'],'gemini_25_shutdown_redirect_extension')
  for identity_retired in retirement['identities']:
   self.assertEqual(approved[identity_retired],retirement['projection_before_sha256'][identity_retired])
   approved[identity_retired]=retirement['projection_after_sha256'][identity_retired]
  redirect_1202=REVERIFY_1202_REDIRECT;self.assertEqual(redirect_1202['base_release'],'gemini_25_retirement_2026_12_01_extension')
  for identity_redirect in redirect_1202['identities']:
   self.assertEqual(approved[identity_redirect],redirect_1202['projection_before_sha256'][identity_redirect])
   approved[identity_redirect]=redirect_1202['projection_after_sha256'][identity_redirect]
  redirect_1220=SCOPE['reverify_2026_12_20_redirect_extension']
  self.assertEqual(redirect_1220['base_release'],'reverify_2026_12_02_redirect_extension')
  identity_pro='google-gemini/gemini-2.5-pro'
  self.assertEqual(approved[identity_pro],redirect_1220['projection_before_sha256'][identity_pro])
  approved[identity_pro]=redirect_1220['projection_after_sha256'][identity_pro]
  redirect_1228=SCOPE['reverify_2026_12_28_redirect_extension']
  for identity_redirect in redirect_1228['identities']:
   self.assertEqual(approved[identity_redirect],redirect_1228['projection_before_sha256'][identity_redirect])
   approved[identity_redirect]=redirect_1228['projection_after_sha256'][identity_redirect]
  redirect_g25f_1222=SCOPE['gemini_35_flash_lite_batch_cache_1222_redirect_extension']
  self.assertEqual(redirect_g25f_1222['base_release'],'gemini_25_retirement_2026_12_01_extension')
  identity_g25f='google-gemini/gemini-2.5-flash'
  self.assertEqual(approved[identity_g25f],redirect_g25f_1222['projection_before_sha256'][identity_g25f])
  approved[identity_g25f]=redirect_g25f_1222['projection_after_sha256'][identity_g25f]
  apply_reverify_1105(self,approved,before_sol_list_price(current,'data/pricing-v2-preview/generated/model-pricing.v2.json',lambda d:d['models']),'data/pricing-v2-preview/generated/model-pricing.v2.json',lambda d:d['models'])
  apply_sol_list_price_1202(self,approved,current,'data/pricing-v2-preview/generated/model-pricing.v2.json',lambda d:d['models'],'projection')
  apply_sol_reverify_1228(self,approved,current,'data/pricing-v2-preview/generated/model-pricing.v2.json',lambda d:d['models'],'projection')
  apply_spark_13_contributor_1217(self,approved,current,'data/pricing-v2-preview/generated/model-pricing.v2.json',lambda d:d['models'],'projection')
  apply_published_projection_1228(self,old,current,approved)
  # Only the mini lifecycle changed. Retain the prior row digest as a precondition.
  mini_id='openai/gpt-4.1-mini'
  mini_before=approved.get(mini_id,digest(next(row for row in old if key(row)==mini_id)))
  self.assertEqual(mini_before,'a24e06f3af260b714361dc394f52262a58393278789ddf37907efff8995a20cc')
  mini=next(row for row in current if key(row)==mini_id)
  self.assertEqual(mini['lifecycleStatus'],'deprecated')
  self.assertEqual(digest(dict(mini,lifecycleStatus='active')),mini_before)
  approved[mini_id]=digest(mini)
  # Compatibility ID: only remove current selection, retaining the factual rates.
  chat_id='openai/chatgpt-chat-latest'
  before=approved.get(chat_id,digest(next(row for row in old if key(row)==chat_id)))
  self.assertEqual(before,'9cd2b918771ed8a6d13b7d49c5d4aaa6601b9a60bd0c4c813e37461455c0f882')
  approved[chat_id]='6eee8ac78e43a7d5fe80da4df71c8df59215c829729140da27d114d0f26eb5f0'
  aya_id='cohere/aya-expanse-32b'
  self.assertEqual(approved[aya_id],'a3e5dbed81dd08c92dce9ba2068c045589f8800bb3847e61e8e19d5adff86465')
  approved[aya_id]='bc60ebb524823d2ea1db70feb0e89aeb757fde7f89ba2bd6bc115e226af6172b'
  codestral='mistral-ai/codestral-2508'
  previous=next((digest(r) for r in old if key(r)==codestral),None)
  self.assertEqual(approved.get(codestral,previous),'f6442c43a2e4e41778d8a4f76ff16059404fba945794a862fe85d01c2cfba20f')
  approved[codestral]='8b2edd28b44c684eadc5136a3ef502283a4758789a41a118ed28da498b47bfc2'
  # Cloud permits only existing active projects. No new quote or binding approval.
  vertex='google-cloud/vertex-gemini-3.6-flash'
  previous=next((digest(r) for r in old if key(r)==vertex),None)
  self.assertEqual(approved.get(vertex,previous),'0a3af2256a1b9455c61d91d7e1ce1fd5e87393570d9e16583e62b6e69131ff2a')
  approved[vertex]='a58a07c527fba22162a80be9a10bd2bd6146c2dc17b1f6714fd5aebf60f73700'
  scheduled={
   'google-cloud/vertex-gemini-3.6-flash': ('a58a07c527fba22162a80be9a10bd2bd6146c2dc17b1f6714fd5aebf60f73700', 'f60bc0934524ace5df6786b99dda48695e23309b2240eef376cf67b03e24999c'),
   'google-cloud/vertex-gemini-3.7-flash': ('8128802e71d0919a75555d8302155ee015c559e8ee1df7369091ae1dd9a582dd', '741160eff48959dff8ee45786a486dfe189e283413cd0642f6812eba6b588fdc'),
   'google-cloud/vertex-gemini-3.8-flash': ('834e17bf6ce8379c5dae2595c9d2a0213e2e67fb3d55c6f17507a110b74f96b2', '1f06287e2f0858706ef45e4cdd70ae6a959bde04ea72d40ad7d7a678d08e945e'),
   'google-gemini/gemini-2.5-pro': ('925e153cb29ce35461cca144186f8e415c889a1afe1bcc42a45399d5d23cf36f', '2cf8ce4a74272425499fff60a23bf0b5bd998fee563a79275678e50a65065760'),
   'google-gemini/gemini-3.5-flash': ('a359ab2c881990533ca73ee1e1cce1560bb0da627cd05a33bd15893a497a3bad', '9d310bcb6e5750a62e44ef771afddee29df2875a9f2fe1abf9c4cea4103d2fa8'),
   'google-gemini/gemini-3.6-flash': ('a36754aba0f00c5e0225d4cabee6900d287fd162393716ec08af571b9578a014', 'e0f4174374f6df61e25709dd63ccda665c7271f60cb97380fe9605727b4e5dbb'),
   'google-gemini/gemini-3.7-flash': ('7d7da5a0599e019ea6425b8f4b7cdfe90f40907f50c83e08f9b7a9e859d12cc0', 'fe2b2e31c01679542bf3c8d1c9fddf86fa0013da5ec87469550053ec42f53ee3'),
   'google-gemini/gemini-3.8-flash': ('ccd8829f70c00d182b13e6d23cc3aa3929928bd30bc345c3d4684c8b95365e1f', '6526357cae5e906113e88ead55ef8c4a5719c90ae262e3b57fe12df9847dbe3d'),
   'google-gemini/gemini-3.8-flash-lite-tts': ('addcfb87be442d3ae8c08bd983509cfd0055106cd24fc4648002b3c54c5dcdd0', 'd808c1b3654a6f5dca3f92b2effee78051c3c3731e71ec171aaf72f531ee78bc'),
   'google-gemini/gemini-3.8-flash-tts': ('4c2e117909f1b789b00f73b8c734d12c6605b4b9087396da0b6e737e30e01de5', '9965357884c6642902c805c31f61c09488a26098af6df21ebc9ef6cddd556164'),
  }
  for identity,(prior,after) in scheduled.items():
   self.assertEqual(approved.get(identity,digest(old_projection.get(identity,{}))),prior)
   approved[identity]=after
  idx=next(i for i,row in enumerate(current) if key(row)==codestral)
  for field in ('lifecycleStatus', 'defaultSafe', 'pricingComponents', 'priceRecords', 'verifiedAt', 'selectedPriceRecordId', 'blockedFromDefaultReasons'):
   changed=current.copy()
   changed[idx]={**current[idx],field:'tampered'}
   with self.assertRaisesRegex(AssertionError,'unapproved change: '+codestral):verify_rows(old,changed,approved)
  idx=next(i for i,row in enumerate(current) if key(row)==vertex)
  for field in ('defaultSafe', 'blockedFromDefaultReasons', 'selectedPriceRecordId', 'selectedBatchPriceRecordId', 'pricingComponents', 'bindingStatus', 'accessStatus', 'retirementDate'):
   changed=current.copy()
   changed[idx]={**current[idx],field:'tampered'}
   with self.assertRaisesRegex(AssertionError,'unapproved change: '+vertex):verify_rows(old,changed,approved)
  verify_rows(old,current,approved)
  i=next(i for i,row in enumerate(current) if key(row)==aya_id)
  for field in ('defaultSafe','bindingStatus','accessStatus','lifecycleStatus','verifiedAt','checkedAt',
                'selectedPriceRecordId','selectedBillingPriceRecordId','pricingComponents','priceRecords','governanceClass'):
   mutated=current.copy()
   mutated[i]={**current[i],field:'tampered'}
   with self.assertRaisesRegex(AssertionError,'unapproved change: '+aya_id):verify_rows(old,mutated,approved)
  # Mutate detached rows so every check exercises the original full verifier.
  for release in SCOPE['published_projection_1228']:
   for identity in release['rows']:
    i=next(i for i,row in enumerate(current) if key(row)==identity)
    for field in ('verifiedAt','checkedAt','verifiedSourceRefs','checkedSourceRefs','defaultSafe','retirementDate'):
     mutated=current.copy()
     mutated[i]={**current[i],field:'tampered'}
     with self.assertRaisesRegex(AssertionError,'unapproved change:'):verify_rows(old,mutated,approved)
    for j in range(len(current[i]['pricingComponents'])):
     mutated=current.copy()
     mutated[i]=copy.deepcopy(current[i])
     mutated[i]['pricingComponents'][j]['amount']='999'
     with self.assertRaisesRegex(AssertionError,'unapproved change:'):verify_rows(old,mutated,approved)
  mutated=copy.deepcopy(current);next(r for r in mutated if r['id']=='gpt-6-luna')['pricingComponents'][0]['amount']='999'
  with self.assertRaisesRegex(AssertionError,'unapproved change: openai/gpt-6-luna'):verify_rows(old,mutated,approved)
  mutated=copy.deepcopy(current);next(r for r in mutated if r['id']=='gemini-2.5-flash-image')['retirementDate']='2027-03-16'
  with self.assertRaisesRegex(AssertionError,'unapproved change'):verify_rows(old,mutated,approved)
  mutated=copy.deepcopy(current);next(r for r in mutated if r['id']=='mistral-large-4')['inputPrice']=0.68
  with self.assertRaisesRegex(AssertionError,'unapproved change: '+mistral['identity']):verify_rows(old,mutated,approved)
 def test_all_current_events_exact_and_correction_is_not_provider_event(self):
  verify_checkpoint(CHECKPOINT)
  _,_,events=verify_kimi_k32_flash_event_bytes((ROOT/EVENTS_PATH).read_bytes())
  self.assertFalse(any(e['model_id']=='gemini-2.5-flash-image' and e['detected_at']=='2026-10-09' for e in events))
 def test_event_digest_pinned_to_approved_commit(self):
  self.assertEqual(SCOPE['events_source_commit'],'1c7ec3eca94f0bfdc99b7ae18616bdce38be8833')
  self.assertEqual(SCOPE['events_sha256'],'a04e3fbb1d4cb049f2d9cfcadfca3b6383fc1bcdc3df6ca0ee6cfddc38e706ed')
  self.assertEqual(SCOPE['events_newline_policy'],'uniform-lf-or-crlf-to-lf')
  raw=approved_event_bytes();self.assertNotIn(b'\r',raw);self.assertEqual(verify_event_bytes(raw),raw);self.assertEqual(len(raw.splitlines()),35)
 def test_e1_checkpoint_identity_scope_and_increment(self):
  self.assertEqual(len(SCOPE['event_checkpoints']),1);blob,rows=verify_checkpoint();self.assertEqual(len(blob.splitlines()),37);self.assertEqual(len(rows),37)
 def test_argon_release_is_the_38_event_base_of_the_mistral_release(self):
  current=(ROOT/EVENTS_PATH).read_bytes();_,lines,rows=verify_kimi_k32_flash_event_bytes(current)
  kimi_id=SCOPE['kimi_k32_flash_20261229_event_extension']['appended_event_id']
  _,lines,rows=verify_gpt_realtime_21_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id']!=kimi_id))
  rt21_ids=set(SCOPE['gpt_realtime_21_20261223_event_extension']['appended_event_ids'])
  _,lines,rows=verify_gpt_live_1_deprecation_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in rt21_ids))
  live1_ids=set(SCOPE['gpt_live_1_deprecation_20261223_event_extension']['appended_event_ids'])
  _,lines,rows=verify_claude_56_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in live1_ids))
  claude_ids=set(SCOPE['claude_56_event_extension']['appended_event_ids'])
  _,lines,rows=verify_gemini_helium_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in claude_ids))
  helium_ids=set(SCOPE['gemini_helium_event_extension']['appended_event_ids'])
  _,lines,rows=verify_cohere_parse_51_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in helium_ids))
  parse_ids=set(SCOPE['cohere_parse_51_event_extension']['appended_event_ids'])
  _,lines,rows=verify_mistral_5_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in parse_ids))
  mistral_ids=set(SCOPE['mistral_5_20261217_event_extension']['appended_event_ids'])
  _,lines,rows=verify_minimax_m4_highspeed_20261216_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in mistral_ids))
  m4h_ids=set(SCOPE['minimax_m4_highspeed_20261216_event_extension']['appended_event_ids'])
  _,lines,rows=verify_gpt_63_astra_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in m4h_ids))
  astra_id=SCOPE['gpt_63_astra_event_extension']['appended_event_id']
  _,lines,rows=verify_muse_ember_11_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id']!=astra_id))
  ember_ids=set(SCOPE['muse_ember_11_event_extension']['appended_event_ids'])
  _,lines,rows=verify_nano_banana_3_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ember_ids))
  banana_id=SCOPE['nano_banana_3_model_added_extension']['appended_event_id']
  _,lines,rows=verify_coverage_audit_20261207_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id']!=banana_id))
  audit_ids=set(COVERAGE_AUDIT_EXTENSION['appended_event_ids'])
  normalized,lines,rows=verify_glm54_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in audit_ids))
  self.assertEqual(normalized,normalize_event_newlines(b''.join(lines)));self.assertEqual(len(rows),104)
  glm_ids=set(SCOPE['glm_54_model_added_extension']['appended_event_ids'])
  normalized,lines,rows=verify_openai_price_1202_release_event_bytes(b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in glm_ids))
  current=b''.join(lines)
  self.assertEqual(normalized,normalize_event_newlines(current));self.assertEqual(len(rows),102)
  openai_ids=set(OPENAI_PRICE_1202_EXTENSION['appended_event_ids']);gemini_1201_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in openai_ids)
  normalized,lines,rows=verify_gemini_1201_release_event_bytes(gemini_1201_release);self.assertEqual(len(rows),100)
  price_ids=set(GEMINI_1201_PRICE_EXTENSION['appended_event_ids']);genie_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in price_ids)
  normalized,lines,rows=verify_genie_4_release_event_bytes(genie_release);self.assertEqual(len(rows),98)
  genie_ids=set(GENIE_EXTENSION['appended_event_ids']);neon_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in genie_ids)
  normalized,lines,rows=verify_gemini_4_neon_release_event_bytes(neon_release);self.assertEqual(len(rows),97)
  neon_ids=set(NEON_EXTENSION['appended_event_ids']);gpt62_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in neon_ids)
  normalized,lines,rows=verify_gpt_62_qwen4_release_event_bytes(gpt62_release);self.assertEqual(len(rows),96)
  gpt62_ids=set(GPT_62_QWEN4_EXTENSION['appended_event_ids']);ember_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in gpt62_ids)
  normalized,lines,rows=verify_muse_ember_release_event_bytes(ember_release);self.assertEqual(len(rows),93)
  ember_ids=set(MUSE_EMBER_EXTENSION['appended_event_ids']);h3_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in ember_ids)
  normalized,lines,rows=verify_h3_image_release_event_bytes(h3_release);self.assertEqual(len(rows),92)
  h3_ids=set(H3_IMAGE_EXTENSION['appended_event_ids']);gemini_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in h3_ids)
  normalized,lines,rows=verify_gemini_1113_release_event_bytes(gemini_release);self.assertEqual(len(rows),90)
  gemini_ids=set(GEMINI_1113_EXTENSION['appended_event_ids']);nova_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in gemini_ids)
  normalized,lines,rows=verify_nova_sonic_release_event_bytes(nova_release);self.assertEqual(len(rows),87)
  nova_sonic_ids=set(NOVA_SONIC_EXTENSION['appended_event_ids']);fable_52_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in nova_sonic_ids)
  normalized,lines,rows=verify_fable_52_release_event_bytes(fable_52_release);self.assertEqual(len(rows),85)
  fable_52_ids=set(FABLE_52_EXTENSION['appended_event_ids']);minimax_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in fable_52_ids)
  normalized,lines,rows=verify_minimax_release_event_bytes(minimax_release);self.assertEqual(len(rows),83)
  minimax_ids=set(MINIMAX_EXTENSION['appended_event_ids']);omni_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in minimax_ids)
  normalized,lines,rows=verify_omni_release_event_bytes(omni_release);self.assertEqual(len(rows),81)
  omni_ids=set(OMNI_EXTENSION['appended_event_ids']);cyber_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in omni_ids)
  normalized,lines,rows=verify_cyber_models_release_event_bytes(cyber_release);self.assertEqual(len(rows),79)
  added_ids=set(CYBER_MODELS_EXTENSION['appended_event_ids']);cyber55_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in added_ids)
  normalized,lines,rows=verify_cyber_55_release_event_bytes(cyber55_release);self.assertEqual(len(rows),77)
  cyber_ids=set(CYBER_55_EXTENSION['appended_event_ids']);legacy_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in cyber_ids)
  normalized,lines,rows=verify_legacy_lifecycle_release_event_bytes(legacy_release);self.assertEqual(len(rows),76)
  legacy_ids=set(LEGACY_LIFECYCLE_EXTENSION['appended_event_ids']);rosalind_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in legacy_ids)
  normalized,lines,rows=verify_rosalind_release_event_bytes(rosalind_release);self.assertEqual(len(rows),71)
  rosalind_ids=set(ROSALIND_EXTENSION['appended_event_ids']);scheduled_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in rosalind_ids)
  normalized,lines,rows=verify_scheduled_release_event_bytes(scheduled_release);self.assertEqual(len(rows),70)
  scheduled_ids=set(SCHEDULED_EXTENSION['appended_event_ids']);p3_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in scheduled_ids)
  normalized,lines,rows=verify_p3_release_event_bytes(p3_release);self.assertEqual(len(rows),67)
  p3_ids=set(P3_EXTENSION['appended_event_ids']);g25_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in p3_ids)
  normalized,lines,rows=verify_gemini_25_release_event_bytes(g25_release);self.assertEqual(len(rows),56)
  g25_ids=set(GEMINI_25_EXTENSION['appended_event_ids']);grok_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in g25_ids)
  normalized,lines,rows=verify_grok_quality_release_event_bytes(grok_release);self.assertEqual(len(rows),54)
  grok_ids=set(GROK_QUALITY_EXTENSION['appended_event_ids']);list_cut_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in grok_ids)
  normalized,lines,rows=verify_mistral_list_cut_release_event_bytes(list_cut_release);self.assertEqual(len(rows),53)
  list_cut_ids=set(MISTRAL_LIST_CUT_EXTENSION['appended_event_ids']);kimi_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in list_cut_ids)
  _,lines,rows=verify_kimi_k2_release_event_bytes(kimi_release);self.assertEqual(len(rows),52)
  kimi_ids=set(KIMI_K2_EXTENSION['appended_event_ids']);backfill_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in kimi_ids)
  _,lines,rows=verify_backfill_release_event_bytes(backfill_release);self.assertEqual(len(rows),50)
  backfill_ids=set(BACKFILL_EXTENSION['appended_event_ids']);tts_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in backfill_ids)
  _,lines,rows=verify_tts_cache_release_event_bytes(tts_release);self.assertEqual(len(rows),41)
  tts_ids=set(TTS_CACHE_EXTENSION['appended_event_ids']);mistral_release=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in tts_ids)
  _,lines,rows=verify_mistral_release_event_bytes(mistral_release);self.assertEqual(len(rows),39)
  mistral_ids=set(MISTRAL_EXTENSION['appended_event_ids']);argon_base=b''.join(line for line,row in zip(lines,rows) if row['event_id'] not in mistral_ids)
  _,_,argon_rows=verify_release_event_bytes(argon_base);self.assertEqual(len(argon_rows),38)
 def test_event_lf_and_crlf_have_same_approved_digest(self):
  historical=approved_event_bytes();self.assertEqual(verify_event_bytes(historical),historical);self.assertEqual(verify_event_bytes(historical.replace(b'\n',b'\r\n')),historical)
  current=checkpoint_event_bytes();self.assertEqual(verify_current_event_bytes(current)[0],current);self.assertEqual(verify_current_event_bytes(current.replace(b'\n',b'\r\n'))[0],current)
  release=normalize_event_newlines((ROOT/EVENTS_PATH).read_bytes());self.assertEqual(verify_kimi_k32_flash_event_bytes(release)[0],release);self.assertEqual(verify_kimi_k32_flash_event_bytes(release.replace(b'\n',b'\r\n'))[0],release)
 def test_event_field_mutations_rejected(self):
  historical=approved_event_bytes();rows=[json.loads(line) for line in historical.splitlines()];self.assertEqual(encode(rows),historical)
  def fields(value,path=()):
   if isinstance(value,dict):
    for name,child in value.items():yield path+(name,);yield from fields(child,path+(name,))
   elif isinstance(value,list):
    for index,child in enumerate(value):yield path+(index,);yield from fields(child,path+(index,))
  for index,row in enumerate(rows):
   for path in fields(row):
    changed=copy.deepcopy(rows);parent=changed[index]
    for part in path[:-1]:parent=parent[part]
    parent[path[-1]]='P09_UNAPPROVED_MUTATION'
    for newline in (b'\n',b'\r\n'):
     with self.subTest(event=index,field=path,newline=newline):
      with self.assertRaisesRegex(AssertionError,'unapproved historical event content'):verify_event_bytes(encode(changed).replace(b'\n',newline))
 def test_event_add_delete_duplicate_and_reorder_rejected(self):
  lines=approved_event_bytes().splitlines(keepends=True);added=json.loads(lines[0]);added['event_id']='p09-unapproved-event';extra=json.dumps(added,sort_keys=True,separators=(',',':')).encode()+b'\n'
  cases={'delete':b''.join(lines[1:]),'add':b''.join(lines)+extra,'duplicate':b''.join(lines)+lines[0],'reorder':b''.join(list(reversed(lines)))}
  for name,raw in cases.items():
   for newline in (b'\n',b'\r\n'):
    with self.subTest(case=name,newline=newline):
     with self.assertRaisesRegex(AssertionError,'unapproved historical event content'):verify_event_bytes(raw.replace(b'\n',newline))
 def test_current_event_negative_mutations_rejected(self):
  current=(ROOT/EVENTS_PATH).read_bytes();_,lines,rows=event_lines_rows(current);new_ids=set(TTS_CACHE_EXTENSION['appended_event_ids'])
  old_indexes=[i for i,row in enumerate(rows) if row['event_id'] not in new_ids];new_index=next(i for i,row in enumerate(rows) if row['event_id'] in new_ids)
  unexpected=copy.deepcopy(rows);extra=copy.deepcopy(unexpected[new_index]);extra['event_id']='google-gemini:unexpected:cached_price_removed:000000000000';extra['dedupe_key']='sha256:'+'0'*64;unexpected.append(extra)
  reordered=list(lines);first,second=old_indexes[:2];reordered[first],reordered[second]=reordered[second],reordered[first]
  old_mutation=copy.deepcopy(rows);old_mutation[old_indexes[0]]['notes']='P09_HISTORICAL_MUTATION'
  new_mutation=copy.deepcopy(rows);new_mutation[new_index]['notes']='P1_APPEND_MUTATION'
  id_mutation=copy.deepcopy(rows);id_mutation[new_index]['event_id']='P1_MUTATED_EVENT_ID'
  key_mutation=copy.deepcopy(rows);key_mutation[new_index]['dedupe_key']='sha256:'+'f'*64
  cases={'delete':b''.join(lines[1:]),'unexpected':encode(unexpected),'duplicate':current+lines[0],'historical-reorder':b''.join(reordered),'historical-field':encode(old_mutation),'appended-field':encode(new_mutation),'event-id':encode(id_mutation),'dedupe-key':encode(key_mutation)}
  for name,raw in cases.items():
   with self.subTest(case=name):
    with self.assertRaises(AssertionError):verify_tts_cache_release_event_bytes(raw)
 def test_checkpoint_metadata_corruption_rejected(self):
  bad=copy.deepcopy(CHECKPOINT);bad['source_commit']='0'*40
  with self.assertRaisesRegex(AssertionError,'unresolvable git object'):verify_checkpoint(bad)
  bad=copy.deepcopy(CHECKPOINT);bad['parent_commit']='0'*40
  with self.assertRaisesRegex(AssertionError,'incorrect checkpoint parent'):verify_checkpoint(bad)
  bad=copy.deepcopy(CHECKPOINT);bad['full_events_sha256']='0'*64
  with self.assertRaisesRegex(AssertionError,'unapproved current event content'):verify_checkpoint(bad)
 def test_event_invalid_or_mixed_newlines_rejected(self):
  for contract,lf,verify in (('historical',approved_event_bytes(),verify_event_bytes),('checkpoint',checkpoint_event_bytes(),verify_current_event_bytes),('release',(ROOT/EVENTS_PATH).read_bytes(),verify_tts_cache_release_event_bytes)):
   crlf=lf.replace(b'\n',b'\r\n');cases={'mixed-lf':lf.replace(b'\n',b'\r\n',1),'mixed-crlf':crlf.replace(b'\r\n',b'\n',1),'bare-cr':lf.replace(b'\n',b'\r'),'crcrlf':lf.replace(b'\n',b'\r\r\n'),'missing-final':lf[:-1],'blank-line':lf+b'\n','unicode-separator':lf.replace(b'\n',b'\xe2\x80\xa8',1)}
   for name,raw in cases.items():
    with self.subTest(contract=contract,case=name):
     with self.assertRaises(AssertionError):verify(raw)
 def test_resolved_conflict_keeps_historical_assertion(self):
  # Resolved 2026-11-09: the Deprecations page and the Pricing page warning both give shutdown 2027-03-15 and
  # gemini-3.1-flash-lite-image. The conflict record leaves canonical; history keeps the old 2026-10-02 assertion.
  row=next(r for r in read('data/canonical/models.json') if r['model_id']=='gemini-2.5-flash-image')
  self.assertNotIn('lifecycle_conflict',row)
  self.assertEqual((row['status'],row['lifecycle']),('deprecated',{'retirement_date':'2027-03-15','replacement_model_id':'gemini-3.1-flash-lite-image'}))
  self.assertTrue(all(row['pricing'][k] is None for k in ('input','output','cached_input')))
  historical=[json.loads(l) for l in (ROOT/'data/history/google-gemini/gemini-2.5-flash-image.jsonl').read_text().splitlines()]
  self.assertTrue(any(r.get('lifecycle',{}).get('retirement_date')=='2026-10-02' for r in historical))
  report=read('data/pricing-v2-preview/phase2-conflict-resolution-report.json');self.assertNotIn('google-gemini/gemini-2.5-flash-image',report['unresolvedIdentitiesAfter'])
if __name__=='__main__':unittest.main()
