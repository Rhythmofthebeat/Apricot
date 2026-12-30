"""Run:  .venv/bin/python tests/test_candidate_data.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import candidate_data as cd

failed = 0
def check(name, cond, extra=""):
    global failed
    print("PASS" if cond else "FAIL", name, "" if cond else extra); failed += 0 if cond else 1

s = lambda t, n=(): cd.scrub_pii(t, n)
check("email removed", s("write to jane.doe@example.com today") == "write to [email] today")
check("phone removed (US)", "[phone]" in s("call 512-555-0187 anytime") and "555" not in s("call 512-555-0187"))
check("phone removed (intl)", "[phone]" in s("+44 20 7946 0958") and "7946" not in s("+44 20 7946 0958"))
check("phone removed (parens)", "[phone]" in s("(415) 555-2671"))
check("linkedin / github links removed", "[link]" in s("see linkedin.com/in/janedoe and github.com/jane") and "janedoe" not in s("linkedin.com/in/janedoe"))
check("https urls removed", s("my site https://jane.dev/about!") .startswith("my site [link]"))
check("SSN-style id removed", "[id]" in s("ssn 123-45-6789"))
check("street address removed", "[address]" in s("I live at 1200 Maple Avenue now"))
check("long account numbers removed", "[number]" in s("account 4111111111111111"))
check("known first name removed, any case", s("Hi, I'm JANE and jane works hard", ["Jane"]) == "Hi, I'm [name] and [name] works hard")
check("name is matched as a whole word only", s("janet is different", ["jane"]) == "janet is different")
check("ordinary numbers and years survive", s("5 years, 2 million events, 40% faster, in 2024") == "5 years, 2 million events, 40% faster, in 2024")
check("ordinary prose is untouched", s("I scaled a Kafka pipeline to 2M events/sec") == "I scaled a Kafka pipeline to 2M events/sec")
check("empty / None safe", s("") == "" and s(None) == "")
check("name hints come from the email too", "jane" in cd.name_hints("Jane", "jane.doe99@example.com") and "doe" in cd.name_hints("Jane", "jane.doe99@example.com"))

p1, p2 = cd.pseudonym(7, "secret-a"), cd.pseudonym(7, "secret-a")
check("pseudonym is stable for one person", p1 == p2)
check("different people differ", cd.pseudonym(8, "secret-a") != p1)
check("a different server secret gives a different id (not reproducible without it)", cd.pseudonym(7, "secret-b") != p1)
check("pseudonym does not contain the user id", "7" != p1 and len(p1) == 16)

rec = cd.record("practice_session", 7, "k", ["Jane"], job_title="Backend Engineer", text="Jane here, jane@x.com")
check("record has no user id, email or name", "jane@x.com" not in str(rec) and "Jane" not in rec["text"] and "user_id" not in rec and rec["candidate"] == cd.pseudonym(7, "k"))
t = cd.scrub_turns([{"role": "user", "content": "I'm Jane, jane@x.com"}, {"role": "system", "content": "x"}, {"role": "assistant", "content": ""}], ["Jane"])
check("turns are scrubbed and filtered to real conversation lines", t == [{"role": "user", "content": "I'm [name], [email]"}], t)
sys.exit(1 if failed else 0)
