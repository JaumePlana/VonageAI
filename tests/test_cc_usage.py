import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "cc_usage", ROOT / ".claude/skills/custom-configuration-usage/scripts/cc_usage.py")
cc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cc)

DEFINITION = ('<ApiInteraction><Request><Url>https://#(MyDomain)/token</Url>'
              '<Header name="Authorization">Bearer #(Token)</Header>'
              '<Body>grant_type=x&amp;client_id=#(ClientID)&amp;client_secret=#(Secret)</Body>'
              '<Json>{"threshold": #(Limit), "a": 1}</Json></Request></ApiInteraction>')


def applet(text):
    return {"listing": {"name": "DC", "appletType": "Data Connector"},
            "dc": {"fields": {"ApiInteractionDefinition": text}, "model": {"CustomAccountConfigs": ["MyDomain"]}}}


def test_where_a_reference_is_never_shows_values():
    found = {r["name"]: r["place"] for r in cc.references(applet(DEFINITION))}
    assert found == {"MyDomain": "<Request> > <Url>", "Token": "<Request> > <Header Authorization>",
                     "ClientID": "<Request> > <Body> parameter client_id",
                     "Secret": "<Request> > <Body> parameter client_secret",
                     "Limit": '<Request> > <Json> JSON key "threshold"'}
    assert all("Bearer" not in p and "https" not in p for p in found.values())


def test_the_account_list_is_not_a_reference():
    assert [r["name"] for r in cc.references(applet("#(MyDomain)"))] == ["MyDomain"]
    assert cc.account_list([{"applets": [applet("")]}]) == ["MyDomain"]
