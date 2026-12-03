"""Separate owner control row; never write the PAPER checkpoint from UI.
Optional SQL migration is required before switches become available.
"""
from .strategy_lab_registry import BY_ID
from .remote_checkpoint import RemoteError,RemoteConflict

def _validate(row):
    if not isinstance(row,dict) or type(row.get("version")) is not int or type(row.get("enabled")) is not bool:
        raise RemoteError("Invalid strategy control")
    disabled=row.get("disabled")
    if not isinstance(disabled,list) or not all(isinstance(s,str) and s in BY_ID for s in disabled):
        raise RemoteError("Invalid disabled IDs")
    return {"version":row["version"],"enabled":row["enabled"],"disabled":sorted(set(disabled))}

def read_control(remote):
    response=remote._call("GET","fokus_strategy_lab_control",params={"id":"eq.main","select":"version,enabled,disabled"})
    rows=response.json()
    if not isinstance(rows,list) or len(rows)!=1:raise RemoteError("Missing owner control")
    return _validate(rows[0])

def save_control(remote,expected_version,enabled,disabled):
    row=_validate({"version":expected_version,"enabled":enabled,"disabled":list(disabled)})
    response=remote._call("PATCH","fokus_strategy_lab_control",
        params={"id":"eq.main","version":"eq."+str(expected_version),"select":"version,enabled,disabled"},
        json={**row,"version":expected_version+1},prefer="return=representation")
    rows=response.json()
    if not isinstance(rows,list) or len(rows)!=1:raise RemoteConflict("Owner settings changed; reload")
    saved=_validate(rows[0])
    if saved["version"]!=expected_version+1:raise RemoteError("Unconfirmed settings")
    return saved
