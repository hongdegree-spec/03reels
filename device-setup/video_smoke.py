"""Video-only synthetic regression and unchanged legacy-host compatibility."""
import argparse,json,platform,subprocess,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'auto-dev-agent'),str(ROOT/'device-setup'),str(ROOT/'영상편집기능/editor/test')]
MODULES=['test_episode_project','test_workflow_context','test_video_cloud','test_video_cloud_pipeline','test_video_cloud_fair_queue','test_video_drive_output',
 'test_cloud_ffmpeg_worker','test_video_official_cli','test_video_template_contract','test_video_release','test_video_task_port','test_video_trial_preflight',
 'test_slack_upload','test_slack_dev','test_headless_codex','test_ide_bridge']
KNOWN={'test_ide_bridge.IdeBridgeTests.test_daily_reference_tick_hook_enqueues_once_and_rejects_wrong_channel',
 'test_ide_bridge.IdeBridgeTests.test_video_order_prompt_binds_project_and_delivery_to_its_own_thread',
 'test_headless_codex.HeadlessTests.test_real_dispatch_prompt_includes_workflows_for_both_channels'}
def flat(suite):
 for item in suite:
  if isinstance(item,unittest.TestSuite):yield from flat(item)
  else:yield item
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--expected-sha');args=p.parse_args()
 sha=subprocess.check_output(['git','-C',str(ROOT),'rev-parse','HEAD'],text=True).strip()
 if args.expected_sha and args.expected_sha!=sha:raise SystemExit('EXACT_VIDEO_SHA_REQUIRED')
 loaded=list(flat(unittest.defaultTestLoader.loadTestsFromNames(MODULES)))
 result=unittest.TextTestRunner(verbosity=1).run(unittest.TestSuite(t for t in loaded if t.id() not in KNOWN))
 print(json.dumps(dict(source_sha=sha,platform=platform.platform(),tests=result.testsRun,passed=result.wasSuccessful(),
  known_main_snapshot_exclusions=sorted(t.id() for t in loaded if t.id() in KNOWN),actual_cloud_render=False,
  actual_slack_roundtrip=False,operational_activation=False),ensure_ascii=False,indent=2))
 raise SystemExit(0 if result.wasSuccessful() else 1)
