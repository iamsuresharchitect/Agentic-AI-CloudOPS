from cloudops.actions.catalogue import get_action
from cloudops.actions.ec2 import NoParams, ResizeParams, RestartServiceParams, CleanupParams, ExtendVolumeParams
from tests.actions.conftest import BUILD_ACCT, R, diag_output, ec2_ref, make_instance


def _ec2(aws):
    return aws.read_client("ec2", BUILD_ACCT, R)


def _state(aws, iid):
    return _ec2(aws).describe_instances(InstanceIds=[iid])["Reservations"][0]["Instances"][0]


def test_start_precheck_blocks_when_already_running(aws, actx):
    inst = make_instance(aws, BUILD_ACCT, R)
    r = get_action("ec2.start").precheck(actx, ec2_ref(inst["InstanceId"]), NoParams())
    assert not r.ok and "already running" in r.reason


def test_start_execute_and_verify(aws, actx):
    iid = make_instance(aws, BUILD_ACCT, R)["InstanceId"]
    _ec2(aws).stop_instances(InstanceIds=[iid])
    spec = get_action("ec2.start")
    assert spec.precheck(actx, ec2_ref(iid), NoParams()).ok
    res = spec.execute(actx, ec2_ref(iid), NoParams())
    assert res.ok and res.request_ids
    assert spec.verify(actx, ec2_ref(iid), NoParams()).ok


def test_reboot_requires_running(aws, actx):
    iid = make_instance(aws, BUILD_ACCT, R)["InstanceId"]
    _ec2(aws).stop_instances(InstanceIds=[iid])
    assert not get_action("ec2.reboot").precheck(actx, ec2_ref(iid), NoParams()).ok


def test_stop_start_returns_running(aws, actx):
    iid = make_instance(aws, BUILD_ACCT, R)["InstanceId"]
    spec = get_action("ec2.stop_start")
    assert spec.execute(actx, ec2_ref(iid), NoParams()).ok
    assert _state(aws, iid)["State"]["Name"] == "running"


def test_resize_running_instance(aws, actx):
    iid = make_instance(aws, BUILD_ACCT, R)["InstanceId"]
    spec = get_action("ec2.resize")
    p = ResizeParams(instance_type="t3.large")
    assert spec.precheck(actx, ec2_ref(iid), p).ok
    assert spec.execute(actx, ec2_ref(iid), p).ok
    inst = _state(aws, iid)
    assert inst["InstanceType"] == "t3.large" and inst["State"]["Name"] == "running"
    assert spec.verify(actx, ec2_ref(iid), p).ok


def test_resize_precheck_blocks_same_type(aws, actx):
    iid = make_instance(aws, BUILD_ACCT, R)["InstanceId"]
    assert not get_action("ec2.resize").precheck(actx, ec2_ref(iid), ResizeParams(instance_type="t3.small")).ok


def test_restart_service_precheck_blocks_when_service_recovered(aws, actx, ssm_fake):
    iid = make_instance(aws, BUILD_ACCT, R)["InstanceId"]
    ssm_fake.ping[iid] = "Online"
    ssm_fake.outputs = [diag_output("running")]
    r = get_action("ec2.restart_service").precheck(actx, ec2_ref(iid), RestartServiceParams(service_name="nginx"))
    assert not r.ok and "already running" in r.reason


def test_restart_service_precheck_blocks_when_ssm_offline(aws, actx, ssm_fake):
    iid = make_instance(aws, BUILD_ACCT, R)["InstanceId"]
    r = get_action("ec2.restart_service").precheck(actx, ec2_ref(iid), RestartServiceParams(service_name="nginx"))
    assert not r.ok and "SSM" in r.reason


def test_restart_service_execute_runs_fix_document_and_verifies_twice(aws, actx, ssm_fake):
    iid = make_instance(aws, BUILD_ACCT, R)["InstanceId"]
    ssm_fake.ping[iid] = "Online"
    spec, p = get_action("ec2.restart_service"), RestartServiceParams(service_name="nginx")
    assert spec.execute(actx, ec2_ref(iid), p).ok
    assert ssm_fake.commands[-1]["DocumentName"] == "CloudOps-Fix-RestartService"
    assert ssm_fake.commands[-1]["Parameters"] == {"ServiceName": ["nginx"]}
    ssm_fake.outputs = [diag_output("running"), diag_output("running")]
    assert spec.verify(actx, ec2_ref(iid), p).ok


def test_restart_service_verify_fails_if_service_crashes_again(aws, actx, ssm_fake):
    iid = make_instance(aws, BUILD_ACCT, R)["InstanceId"]
    ssm_fake.ping[iid] = "Online"
    ssm_fake.outputs = [diag_output("running"), diag_output("failed")]
    assert not get_action("ec2.restart_service").verify(actx, ec2_ref(iid), RestartServiceParams(service_name="nginx")).ok


def test_cleanup_precheck_rejects_wrong_platform(aws, actx, ssm_fake):
    iid = make_instance(aws, BUILD_ACCT, R)["InstanceId"]
    ssm_fake.ping[iid] = "Online"
    r = get_action("ec2.cleanup_disk").precheck(actx, ec2_ref(iid), CleanupParams(path_set="windows_temp"))
    assert not r.ok and "platform" in r.reason


def test_cleanup_verify_parses_disk_usage(aws, actx, ssm_fake):
    iid = make_instance(aws, BUILD_ACCT, R)["InstanceId"]
    ssm_fake.ping[iid] = "Online"
    df = "Filesystem Size Used Avail Use% Mounted on\n/dev/xvda1 20G 12G 8G 60% /\n"
    ssm_fake.outputs = [{"Status": "Success", "StandardOutputContent": df, "StandardErrorContent": ""}]
    assert get_action("ec2.cleanup_disk").verify(actx, ec2_ref(iid), CleanupParams(path_set="linux_logs")).ok


def test_extend_volume_rejects_more_than_double(aws, actx):
    inst = make_instance(aws, BUILD_ACCT, R)
    vol = _ec2(aws).describe_volumes(Filters=[{"Name": "attachment.instance-id", "Values": [inst["InstanceId"]]}])["Volumes"][0]
    p = ExtendVolumeParams(volume_id=vol["VolumeId"], new_size_gb=vol["Size"] * 2 + 1)
    r = get_action("ec2.extend_volume").precheck(actx, ec2_ref(inst["InstanceId"]), p)
    assert not r.ok and "2x" in r.reason


def test_extend_volume_rejects_volume_not_attached_to_target(aws, actx):
    inst = make_instance(aws, BUILD_ACCT, R)
    other = _ec2(aws).create_volume(AvailabilityZone="us-east-1a", Size=8)
    r = get_action("ec2.extend_volume").precheck(actx, ec2_ref(inst["InstanceId"]),
                                                 ExtendVolumeParams(volume_id=other["VolumeId"], new_size_gb=10))
    assert not r.ok and "not attached" in r.reason
