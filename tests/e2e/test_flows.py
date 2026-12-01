from cloudops.models import ProposedAction, ResourceRef
from tests.conftest import BUILD_ACCT
from tests.e2e.local_runner import SequenceBrain, run
from tests.handlers.conftest import result
from tests.handlers.fakes import incident
from tests.tools.conftest import make_instance

R = "us-east-1"


def ref(iid):
    return ResourceRef(account_id=BUILD_ACCT, region=R, service="ec2", arn=f"arn:aws:ec2:{R}:{BUILD_ACCT}:instance/{iid}")


def start_fix(iid):
    return result(outcome="fix_proposed", resources=[ref(iid)], root_cause="instance stopped",
                  proposed_actions=[ProposedAction(action_id="ec2.start", target=ref(iid))])


def stopped_instance(env):
    iid = make_instance(env.factory, BUILD_ACCT, R, {"Application": "billing", "Environment": "Build"})["InstanceId"]
    env.factory.read_client("ec2", BUILD_ACCT, R).stop_instances(InstanceIds=[iid])
    return iid


def test_stopped_instance_full_loop_resolves(env):
    iid = stopped_instance(env)
    rec = run(env, incident(short="billing app down"), SequenceBrain([start_fix(iid)]), ["approved"], [])
    assert rec.final == "resolved" and rec.executions == ["ec2.start"]
    assert all(n.startswith("[CloudOps Agent]") for n in rec.notes)
    state = env.factory.read_client("ec2", BUILD_ACCT, R).describe_instances(InstanceIds=[iid])
    assert state["Reservations"][0]["Instances"][0]["State"]["Name"] == "running"


def test_rejected_fix_hands_over_without_write(env):
    iid = stopped_instance(env)
    rec = run(env, incident(), SequenceBrain([start_fix(iid)]), ["rejected"], [])
    assert rec.final == "handed_over" and rec.executions == []
    assert "rejected" in rec.notes[-1]


def test_expired_twice_hands_over(env):
    iid = stopped_instance(env)
    rec = run(env, incident(), SequenceBrain([start_fix(iid), start_fix(iid)]), ["timeout", "timeout"], [])
    assert rec.final == "handed_over" and rec.executions == []
    assert [p["status"] for p in env.snow.proposals] == ["expired", "expired"]
    assert "expired twice" in rec.notes[-1]


def test_app_bug_returns_cannot_fix_with_category(env):
    bug = result(outcome="cannot_fix", confidence="medium", justification_category="application_issue",
                 justification="Lambda raises KeyError in handler code", next_steps=["Fix the code and redeploy"])
    rec = run(env, incident(short="orders api 500s"), SequenceBrain([bug]), [], [])
    assert rec.final == "handed_over" and "application_issue" in rec.notes[-1]
    assert env.snow.assignments[-1][2] == "TechOPS Server Engineer Team"


def test_vague_ticket_asks_then_proceeds(env):
    iid = stopped_instance(env)
    env.snow.incidents["abc"] = incident(short="server slow", env=None, app=None)
    ask = result(outcome="needs_info", confidence="low", environment=None,
                 question="Which application and environment is slow?")
    brain = SequenceBrain([ask, start_fix(iid)])
    rec = run(env, env.snow.incidents["abc"], brain, ["approved"], ["it's billing in Build"])
    assert rec.comments[0].endswith("?") and rec.final == "resolved"
    assert brain.replies == [None, "it's billing in Build"]


def test_unanswered_question_hands_over(env):
    ask = result(outcome="needs_info", confidence="low", question="Which app?")
    rec = run(env, incident(), SequenceBrain([ask]), [], [])
    assert rec.final == "handed_over"


def test_target_recovers_before_execution_is_blocked_not_verify_failed(env):  # Review Focus 3
    iid = make_instance(env.factory, BUILD_ACCT, R)["InstanceId"]  # running: start precheck blocks
    rec = run(env, incident(), SequenceBrain([start_fix(iid)]), ["approved"], [])
    assert rec.final == "handed_over" and rec.executions == []
    assert "nothing was changed" in rec.notes[-1].lower() and "verification did not pass" not in rec.notes[-1]
    assert env.snow.proposals[-1]["status"] == "withdrawn"


def test_unanswered_question_reason(env):
    ask = result(outcome="needs_info", confidence="low", question="Which app?")
    rec = run(env, incident(), SequenceBrain([ask]), [], [])
    assert "did not answer" in rec.notes[-1]


def test_engineer_takeover_during_approval_yields(env):
    iid = stopped_instance(env)
    rec = run(env, incident(), SequenceBrain([start_fix(iid)]), ["takeover"], [])
    assert rec.final == "yielded" and rec.executions == []
    assert env.snow.proposals[-1]["status"] == "withdrawn"
