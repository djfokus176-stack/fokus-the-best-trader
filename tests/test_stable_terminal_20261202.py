import pandas as pd
import pytest
from trader.stable_terminal import verified_bars, chart_positions

def test_chart_requires_valid_actual_ohlc():
    ix=pd.date_range("2026-12-02",periods=3,freq="min",tz="UTC")
    bars=pd.DataFrame({"Open":100.,"High":101.,"Low":99.,"Close":100.},index=ix)
    assert len(verified_bars(bars))==3
    with pytest.raises(ValueError):
        verified_bars(bars.assign(Low=102.))
    with pytest.raises(ValueError):
        verified_bars(bars.set_axis(ix.tz_localize(None)))

def test_cloud_lite_does_not_import_advanced_before_auth():
    from pathlib import Path
    code=Path("app.py").read_text(encoding="utf-8")
    assert code.index("if not _owner_authorized:")<code.index("render_stable_terminal(_early_secret)")
    assert code.index("render_stable_terminal(_early_secret)")<code.index("from trader.market import")
    assert chart_positions({},pd.Timestamp("2026-12-02",tz="UTC"),pd.Timestamp("2026-12-03",tz="UTC"))==[]
