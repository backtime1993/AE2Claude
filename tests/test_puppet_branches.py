import numpy as np
import pytest
from PIL import Image, ImageDraw
from skimage.measure import points_in_poly

from ae2claude_mcp.puppet_branches import plan_branches


def fork(gap=False):
    canvas=Image.new("L",(180,124))
    draw=ImageDraw.Draw(canvas)
    draw.polygon([(10,55),(80,59),(80,65),(10,69)],fill=255)
    draw.polygon([(78,59),(163,18),(164,20),(81,65)],fill=255)
    draw.polygon([(80,59),(161,104),(160,106),(78,65)],fill=255)
    if gap:draw.rectangle((42,45,49,75),fill=0)
    return np.asarray(canvas)


@pytest.mark.parametrize("gap",[False,True])
def test_rooted_fork_and_signed_clearance(gap):
    a=fork(gap)
    plan=plan_branches(a,pin_count=6)
    assert "error" not in plan,plan
    assert plan["pins"][0]["role"]=="root"
    assert [p["role"] for p in plan["pins"]].count("tip")==2
    fork_node=next(p for p in plan["pins"] if p["role"]=="junction")
    assert np.linalg.norm(np.array(fork_node["comp_position"])-[80,62])<2
    for pin in plan["pins"][1:]:assert pin["parent"]<pin["index"]
    if gap:
        assert len(plan["pins"])==7 and not plan["gap_pin_pairs"]
        (index,)=plan["gap_pin_indices"]
        pin=plan["pins"][index]
        assert pin["role"]=="gap" and 42 < pin["comp_position"][0] < 50
        assert pin["parent"] is not None and any(p["parent"]==index for p in plan["pins"])
        x,y=np.floor(pin["comp_position"]).astype(int)
        assert a[y,x]==0 and points_in_poly(np.array([pin["comp_position"]]), np.array(plan["protection_polygon"]))[0]
        polygon=np.asarray(plan["protection_polygon"])
        assert points_in_poly(np.array([[46,62],[144,62],[162,19],[161,105]]),polygon).tolist()==[True,False,True,True]
        ys,xs=np.nonzero(a)
        assert points_in_poly(np.column_stack((xs+.5,ys+.5)),polygon).all()
    else:assert not plan["protection_polygon"]


def test_ambiguous_parts_and_internal_attachment():
    img=np.zeros((48,100),np.uint8)
    img[10:14,10:90]=255
    img[20:24,10:90]=255
    assert plan_branches(img)["error"]=="ambiguous_disconnected_parts"
    img[20:24]=0
    assert plan_branches(img)["error"]=="root_hint_required"
    hinted=plan_branches(img,root_hint=[50,12])
    assert hinted["pins"][0]["role"]=="root"
    assert np.linalg.norm(np.array(hinted["pins"][0]["comp_position"])-[50,12])<2
    assert len([p for p in hinted["pins"] if p["role"]=="tip"])==2


@pytest.mark.parametrize("root", [[12, 12], [108, 12]])
def test_two_protected_gaps_get_one_joint_each(root):
    a=np.zeros((26,122),np.uint8)
    a[10:15,10:111]=255
    a[:,36:43]=0
    a[:,71:79]=0
    tree=plan_branches(a,pin_count=2,root_hint=root)
    joints=[p for p in tree["pins"] if p["role"]=="gap"]
    assert len(tree["pins"])==4 and len(joints)==2
    assert {p["index"] for p in joints}==set(tree["gap_pin_indices"])
    assert joints[1]["parent"]==joints[0]["index"]
    assert all(a[int(p["comp_position"][1]),int(p["comp_position"][0])]==0 for p in joints)
