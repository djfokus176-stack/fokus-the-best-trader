"""Known MID-price excursion bounds for prospective OHLC PAPER positions.

On an intrabar SL/TP exit only the open and modeled exit are known before
exit. Whole terminal-bar extremes could be after exit and are excluded.
Old positions without tracked initial state remain unknown.
"""
from math import isfinite

def excursion_step(side, entry, prior_mae, prior_mfe, bar, exit_mid=None):
    if prior_mae is None or prior_mfe is None:
        return None,None
    direction=1 if side=="LONG" else -1
    points=(float(bar.Open),float(exit_mid)) if exit_mid is not None else (float(bar.Low),float(bar.High))
    moves=[direction*(x-float(entry)) for x in points]
    if not all(isfinite(x) for x in moves):
        return None,None
    return round(max(float(prior_mae),0.,-min(moves)),4),round(max(float(prior_mfe),0.,max(moves)),4)
