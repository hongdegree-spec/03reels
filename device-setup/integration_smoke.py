"""Read-only source/synthetic smoke. Never starts a watcher, worker or daemon.

--portable runs the identical core profile on macOS/Windows CI. --full adds the
legacy Mac regression under an explicit historical intake fixture policy. Known
main snapshot guide limitations remain named exclusions, not production passes.
"""
import argparse,ast,json,platform,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parent.parent
sys.path[:0]=[str(ROOT/'auto-dev-agent'),str(ROOT/'device-setup')]
PORTABLE=['test_dot_recovery','test_dot_runtime','test_dot_return_port','test_dot_cloud_port','test_dot_task_hub','test_pixel_dot','test_dot_policy','test_github_runtime','test_assignment']
LEGACY=['test_device_dispatch','test_pc_dispatch','test_pc_route','test_direct_slack','test_ide_bridge','test_headless_codex','test_vscode_primary','test_slack_dev','test_video_cloud','test_video_cloud_pipeline','test_video_cloud_fair_queue','test_video_cloud_ingress','test_cloud_ffmpeg_worker','test_video_device_integration','test_video_drive_output','test_video_device_drive_compat','test_connection_first','test_isolated_slack_trial','test_cloud_cli_preflight','test_official_media_adapters','test_official_cloud_cli']
SOURCE=['test_device_preflight','test_prepare_source','test_publish_source','test_verify_source']
KNOWN={
 'test_ide_bridge.IdeBridgeTests.test_video_order_prompt_binds_project_and_delivery_to_its_own_thread',
 'test_headless_codex.HeadlessTests.test_real_dispatch_prompt_includes_workflows_for_both_channels',
 'test_ide_bridge.IdeBridgeTests.test_daily_reference_tick_hook_enqueues_once_and_rejects_wrong_channel'}


def flat(suite):
    for item in suite:
        if isinstance(item,unittest.TestSuite):yield from flat(item)
        else:yield item


def run(modules,excluded=()):
    loaded=list(flat(unittest.defaultTestLoader.loadTestsFromNames(modules)))
    skipped=[t.id() for t in loaded if t.id() in excluded]
    result=unittest.TextTestRunner(verbosity=1).run(unittest.TestSuite(t for t in loaded if t.id() not in excluded))
    return dict(passed=result.wasSuccessful(),tests=result.testsRun,known_snapshot_exclusions=skipped)


def main():
    parser=argparse.ArgumentParser(description=__doc__);choice=parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('--portable',action='store_true');choice.add_argument('--full',action='store_true');parser.add_argument('--expected-sha')
    args=parser.parse_args()
    sha=subprocess.check_output(['git','-C',str(ROOT),'rev-parse','HEAD'],text=True).strip()
    if args.expected_sha and sha!=args.expected_sha:raise SystemExit('COMMON_SHA_MISMATCH')
    paths=[p for directory in ('auto-dev-agent','device-setup') for p in (ROOT/directory).glob('*.py')]
    for path in paths:ast.parse(path.read_text(encoding='utf-8'),filename=str(path))
    results=[run(PORTABLE)]
    if args.full:
        if platform.system()!='Darwin':raise SystemExit('FULL_MAC_PROFILE_REQUIRES_MAC; portable profile is separate')
        import channel_ownership
        with tempfile.TemporaryDirectory(prefix='03reels-legacy-fixture-') as tmp:
            policy=Path(tmp)/'legacy-policy.json';policy.write_text(json.dumps(dict(schema_version=2,transport='central_dispatch',coordinator='mac',channels={})),encoding='utf-8')
            with patch.object(channel_ownership,'POLICY',policy):results.append(run(LEGACY,KNOWN))
        results.append(run(SOURCE))
        sys.path.insert(0,str(ROOT/'영상편집기능/editor/test'))
        results.append(run(['test_slack_upload']))
    summary=dict(source_revision=sha,platform=platform.platform(),python=platform.python_version(),profile='full_mac' if args.full else 'portable',
        ast_files=len(paths),results=results,tests=sum(r['tests'] for r in results),business_execution_started=False,
        actual_slack_event_verified=False,actual_two_device_handoff_verified=False,live_queue_connected=False)
    print(json.dumps(summary,ensure_ascii=False,indent=2));return 0 if all(r['passed'] for r in results) else 1


if __name__=='__main__':raise SystemExit(main())
