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
        assert len(plan["pins"])==8
        near,far=plan["gap_pin_pairs"][0]
        n1,n2=plan["pins"][near],plan["pins"][far]
        assert [n1["role"],n2["role"]]==["gap_near","gap_far"] and n2["parent"]==near
        assert 38 < n1["comp_position"][0] < 42 and 50 < n2["comp_position"][0] < 54
        for n in (n1,n2):
            x,y=np.floor(n["comp_position"]).astype(int)
            assert a[y,x]>127 and np.linalg.norm(np.subtract(n["cut_edge"],n["comp_position"]))<2.5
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
