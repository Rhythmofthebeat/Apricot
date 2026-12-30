import importlib.util, pathlib
root = pathlib.Path(__file__).resolve().parent.parent
def load(n):
    spec = importlib.util.spec_from_file_location(n, root / f"{n}.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
sv, pl = load("signup_validation"), load("pipeline")
FREE = {"gmail.com"}

def test_password_policy():
    assert sv.validate_password("Abcdefg1")== []
    assert sv.validate_password("short1A")
    assert sv.validate_password("alllowercase1")
    assert sv.validate_password("NoDigitsHere")
    assert sv.validate_password("Johnsmith1A", email="johnsmith@x.com")

def test_email_rules():
    assert sv.validate_email("a@gmail.com", "candidate", FREE) is None
    assert sv.validate_email("a@gmail.com", "employer", FREE)
    assert sv.validate_email("a@acme.com", "employer", FREE) is None
    assert sv.validate_email("a@mailinator.com", "candidate", FREE)
    assert sv.validate_email("not-an-email", "candidate", FREE)

class A:
    def __init__(s, st, sc): s.status, s.match_score = st, sc

def test_interviewing_not_shortlisted():
    assert pl.stage_for("applied", 85) == "shortlisted"
    assert pl.stage_for("interviewing", 85) == "interviewing"
    f = pl.funnel([A("applied", 90), A("interviewing", 90), A("hired", 95), A("applied", 10)])
    assert f == {"applied": 1, "shortlisted": 1, "interviewing": 1, "hired": 1, "rejected": 0}
    assert sum(f.values()) == 4
