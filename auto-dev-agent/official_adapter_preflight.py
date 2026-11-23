"""Offline configuration audit only. Never arms a queue or invokes a provider."""
import argparse,json
from pathlib import Path


def audit(config):
    reasons={k:[] for k in ('pc_completion','private_input_transfer','cloud_submit','cloud_followup','slack_file_return')}
    def need(stage,value,key):
        if not value:reasons[stage].append(key)
    pc=config.get('pc',{});drive=config.get('drive',{});cloud=config.get('cloud',{});returns=config.get('returns',{})
    for key in ('approved_existing_transport','authenticated_identity','clean_source_revision','worker_database','download_root','source_file_id','source_parent_id','source_mime'):
        need('pc_completion',pc.get(key),key)
    need('pc_completion',pc.get('source_mime')=='video/mp4','approved_mp4_metadata')
    for key in ('existing_provider','connection_id','owner_id','root_id','owner_only_acl_evidence','pc_runtime_authorized','central_runtime_authorized','cloud_runtime_authorized'):
        need('private_input_transfer',drive.get(key),key)
    need('private_input_transfer',drive.get('root_id') not in (None,'','root'),'exact_private_root_not_default_root')
    for key in ('environment_id','official_cli_discovery_evidence','executor_auth_evidence','execution_release','remote_worker_source_sha','remote_source_evidence','input_materialization_evidence'):
        need('cloud_submit',cloud.get(key),key)
    need('cloud_submit',cloud.get('namespace')=='official_cli','cli_environment_namespace')
    # Not a stub implementation: the observed CLI explicitly has no continuation
    # command, so this route is always unsupported. Separate official app tools
    # need a runnable catalog entry, matching app thread ID and host authorization.
    reasons['cloud_followup'].append('official_cli_has_no_declared_same_task_followup')
    for key in ('authorized_app_thread_mapping','app_runtime_tool_access'):
        need('cloud_followup',cloud.get(key),key)
    for key in ('team_id','test_channel_id','approved_root_ts','instruction_id','posting_release','both_consumers_excluded','files_write_evidence','current_review_verifier','prior_sample_exclusion_evidence'):
        need('slack_file_return',returns.get(key),key)
    return dict(configuration_only=True,actual_e2e_verified=False,network_calls=0,
        stages={k:dict(configuration_complete=not v,blockers=v) for k,v in reasons.items()},
        operational_ready=False)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--config',required=True);a=p.parse_args()
    print(json.dumps(audit(json.loads(Path(a.config).read_text())),ensure_ascii=False,indent=2))
