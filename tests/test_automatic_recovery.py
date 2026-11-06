"""Public-data refresh uses caches honestly and never disables other models."""
from datetime import timedelta
from pathlib import Path
import contextlib,io,json,tempfile,unittest
from unittest.mock import patch
import IOG

class AutomaticRecoveryTests(unittest.TestCase):
    def cache(self,root,data):
        p=root/'outputs/beta_features/exogenous.json';p.parent.mkdir(parents=True)
        p.write_text(json.dumps(data));return p

    def test_every_start_requests_updates_even_with_recent_cache(self):
        now=IOG.datetime.now(IOG.KST)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);self.cache(root,dict(end=str(now.date()),last_refresh_attempt_at=now.isoformat(),
                 retrieved_at=now.isoformat(),sources={'funding':dict(status='downloaded',observations=[dict(value=.001)])}))
            response=dict(end=str(now.date()),sources={'funding':dict(status='downloaded',observations=[dict(value=.002)])})
            with patch.object(IOG,'PROJECT_ROOT',root),patch('model.demand.exogenous.fetch_sources',return_value=response) as fetch,contextlib.redirect_stdout(io.StringIO()):
                result=IOG.refresh_exogenous_cache(now)
                IOG.refresh_exogenous_cache(now)
            self.assertEqual(result['status'],'refreshed');self.assertEqual(fetch.call_count,2)

    def test_failed_source_keeps_real_cached_observations_and_reports_error(self):
        now=IOG.datetime.now(IOG.KST);old=[dict(date=str(now.date()),value=.001,available_at=now.isoformat())]
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);p=self.cache(root,dict(start='2020-01-01',end=str(now.date()),sources={
                'funding':dict(status='downloaded',observations=old)}))
            response=dict(start='2020-01-01',end=str(now.date()),sources={
                'funding':dict(status='unavailable',observations=[],error='API offline')})
            with patch.object(IOG,'PROJECT_ROOT',root),patch('model.demand.exogenous.fetch_sources',return_value=response),contextlib.redirect_stdout(io.StringIO()):
                result=IOG.refresh_exogenous_cache(now)
            saved=json.loads(p.read_text())
            self.assertEqual(saved['sources']['funding']['observations'],old)
            self.assertEqual(result['failures']['funding'],'API offline')
            self.assertEqual(result['status'],'partial_or_failed')

    def test_historical_asof_does_not_request_future_data(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(IOG,'PROJECT_ROOT',Path(folder)),patch('model.demand.exogenous.fetch_sources') as fetch:
                result=IOG.refresh_exogenous_cache(IOG.datetime.now(IOG.KST)-timedelta(days=1))
            self.assertEqual(result['status'],'historical_cache');fetch.assert_not_called()

if __name__=='__main__':unittest.main()
