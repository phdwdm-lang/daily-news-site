import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import daily_site as site
import run_audit


class TaskSnapshotTests(unittest.TestCase):
    def board(self):
        baseline = {'schema':3,'revision':7,'tasks':[{'id':'voice','title':'语音过简报'}],
                    'positions':[],'taskOrder':['voice'],'deletedTasks':[],'reliability':{}}
        digest=hashlib.sha256(json.dumps(baseline,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        meta={'schema':3,'revision':7,'stateSha256':digest,'boardId':'page_fixture','sourcePageVersion':3}
        source='const BASELINE=JSON.parse(String.raw`'+json.dumps(baseline,ensure_ascii=False)+'`);\n'
        source+='const BASELINE_META=JSON.parse(String.raw`'+json.dumps(meta)+'`);\nconst tasks=R.clone(BASELINE.tasks);'
        return baseline, source

    def test_legacy_and_formal_baseline_return_complete_tasks_and_versions(self):
        baseline,source=self.board()
        self.assertEqual(run_audit.parse_tasks('const tasks='+json.dumps(baseline['tasks'])+';'),baseline['tasks'])
        snapshot=run_audit.parse_task_snapshot(source)
        self.assertEqual(snapshot['tasks'],baseline['tasks'])
        self.assertEqual(snapshot['baseline_revision'],7)
        self.assertEqual(snapshot['format'],'baseline_tasks_v1')
        self.assertEqual(snapshot['source_sha256'],site.sha256(source.encode()))

    def test_changed_baseline_or_metadata_does_not_silently_pass(self):
        _,source=self.board()
        for changed in [source.replace('语音过简报','改后的任务'), source.replace('"revision": 7','"revision": 8',1),
                        source.replace('const BASELINE_META','const OTHER_META'), source+'\nconst BASELINE={};']:
            with self.subTest(changed=changed[-90:]), self.assertRaises(site.ValidationError):
                run_audit.parse_tasks(changed)

    def test_dynamic_code_interpolation_ambiguous_json_and_suffixes_are_rejected(self):
        _,source=self.board()
        attacks=["const tasks=fetch('https://example.org');", 'const tasks=[]+steal();',
                 source.replace('R.clone(BASELINE.tasks);','R.clone(BASELINE.tasks)+steal();'),
                 source.replace('语音过简报','${steal()}'), source.replace('JSON.parse(String.raw`','eval(`',1),
                 'const tasks=[{"id":"a","id":"b"}];', 'const tasks=[{"id":"a","n":NaN}];',
                 'const tasks=[];const tasks=[];', 'const tasks=[{"id":"a"},{"id":"a"}];']
        for attack in attacks:
            with self.subTest(attack=attack[-100:]), self.assertRaises(site.ValidationError):
                run_audit.parse_tasks(attack)

    def test_reader_never_executes_appended_script_or_requires_browser_runtime(self):
        _,source=self.board()
        with tempfile.TemporaryDirectory() as temp:
            sentinel=Path(temp)/'executed'
            hostile=source+"\nrequire('fs').writeFileSync("+json.dumps(str(sentinel))+",'bad');"
            self.assertEqual(len(run_audit.parse_tasks(hostile)),1)
            self.assertFalse(sentinel.exists())

if __name__=='__main__':unittest.main()
