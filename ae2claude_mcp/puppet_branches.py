"""Plan rooted puppet trees in composition pixels from rendered layer coverage."""
from collections import deque
from itertools import combinations
import math

import numpy as np
from scipy import ndimage
from skimage.draw import line as raster_line
from skimage.measure import approximate_polygon, find_contours
from skimage.morphology import skeletonize


def _unit(vector):
    return vector / max(float(np.linalg.norm(vector)), 1e-9)


def _graph(mask):
    yy, xx = np.nonzero(skeletonize(mask))
    pixels = set(zip(xx.tolist(), yy.tolist()))
    neighbors = {}
    for x, y in pixels:
        adj = []
        for dx, dy in ((-1,0),(0,-1),(1,0),(0,1),(-1,-1),(-1,1),(1,-1),(1,1)):
            n = x+dx, y+dy
            if n in pixels and not (dx and dy and ((x+dx,y) in pixels or (x,y+dy) in pixels)):
                adj.append(n)
        neighbors[x,y] = adj
    # A raster fork can span several adjoining branch pixels.
    ends = sorted(p for p in pixels if len(neighbors[p]) == 1)
    groups = [[p] for p in ends]
    forks = {p for p in pixels if len(neighbors[p]) >= 3}
    while forks:
        group = [forks.pop()]
        for p in group:
            for q in neighbors[p]:
                if q in forks:
                    group.append(q)
                    forks.remove(q)
        groups.append(group)
    owner = {p:i for i,group in enumerate(groups) for p in group}
    nodes = [np.mean(group,axis=0)+0.5 for group in groups]
    edges, seen = {}, set()
    for i, group in enumerate(groups):
        for p in group:
            for q in neighbors[p]:
                if owner.get(q) == i or (p,q) in seen:
                    continue
                path = [p,q]
                while path[-1] not in owner:
                    onward = [n for n in neighbors[path[-1]] if n != path[-2]]
                    if len(onward) != 1:
                        break
                    path.append(onward[0])
                j = owner.get(path[-1])
                if j is None or i == j or (i,j) in edges:
                    return None
                seen.add((path[-1],path[-2]))
                edges[i,j] = np.array(path,dtype=float)+0.5
    return nodes, edges


def _adjacency(n, edges):
    result = [[] for _ in range(n)]
    for (i,j), line in edges.items():
        result[i].append((j,line))
        result[j].append((i,line[::-1]))
    return result


def _length(line):
    return np.r_[0,np.cumsum(np.linalg.norm(np.diff(line,axis=0),axis=1))]


def _sample(line, distances, t):
    return np.array([np.interp(t,distances,col) for col in line.T]).T


def _section(alpha, point, tangent, radius):
    normal = _unit(np.array([-tangent[1],tangent[0]]))
    ticks = np.arange(-radius,radius+.125,.25)
    coords = point + ticks[:,None]*normal
    values = ndimage.map_coordinates(alpha, (coords[:,1]-.5,coords[:,0]-.5),order=1,mode='constant',output=float)
    mid = int(np.argmin(abs(ticks)))
    limit = max(1, .5*values[max(0,mid-2):mid+3].max())
    inside = values >= limit
    if not inside[mid]:
        return point, 1.
    left=mid
    right=mid
    while left and inside[left-1]:
        left-=1
    while right+1<len(inside) and inside[right+1]:
        right+=1
    def crossing(a,b):
        if a==b or values[a]==values[b]:
            return ticks[a]
        return ticks[a]+(limit-values[a])*(ticks[b]-ticks[a])/(values[b]-values[a])
    lo = crossing(left,max(0,left-1))
    hi = crossing(right,min(len(ticks)-1,right+1))
    return point + .5*(lo+hi)*normal, max(.5,hi-lo)


def _measure(alpha, edt, line, t):
    distance = _length(line)
    t = np.clip(t,0,distance[-1])
    p = _sample(line,distance,t)
    radius = edt[int(p[1]),int(p[0])]
    reach = max(2.5,1.35*radius)
    direction = _unit(_sample(line,distance,t+reach)-_sample(line,distance,t-reach))
    c,w = _section(alpha,p,direction,max(4,math.ceil(2.5*radius+2)))
    return c,w,direction


def _protection(alpha, nodes, gaps, margin):
    """Trace a single padded silhouette, following both sides of every fork."""
    pad = math.ceil(margin) + 4
    support = np.pad(alpha > 0, pad)
    for i, j in gaps:
        a, b = (np.floor(nodes[k]).astype(int) + pad for k in (i, j))
        rr, cc = raster_line(a[1], a[0], b[1], b[0])
        support[rr, cc] = True
    distance = ndimage.distance_transform_edt(~support)
    contours = find_contours(distance, margin)
    if not contours:
        raise ValueError("no closed protection contour")
    # The outside path has the greatest enclosed area. Holes in the artwork
    # remain transparent; open negative space between branches stays outside.
    def area(c):
        return abs(np.dot(c[:, 0], np.roll(c[:, 1], 1)) -
                   np.dot(c[:, 1], np.roll(c[:, 0], 1)))
    outer = max(contours, key=area)
    path = approximate_polygon(outer, tolerance=min(1.25, margin / 8))
    if np.allclose(path[0], path[-1]):
        path = path[:-1]
    return np.round(path[:, ::-1] - pad + 0.5, 3)


def plan_branches(alpha, origin=(0,0), pin_count=5, root_hint=None, max_gap=None, alpha_threshold=8):
    """Root, junctions, tips and optional shaft pins. Pixel edges are integer AE coordinates."""
    alpha = np.asarray(alpha,dtype=np.uint8)
    origin = np.asarray(origin,dtype=float)
    if not alpha.size or not alpha.any():
        return {"error":"empty_layer"}
    threshold = max(int(alpha_threshold),int(alpha.max())*.42)
    mask = alpha>=threshold
    labels, components = ndimage.label(mask,structure=np.ones((3,3)))
    if not components:
        return {"error":"empty_layer"}
    if components > 256:
        return {"error":"ambiguous_disconnected_parts","components":int(components)}
    result = _graph(mask)
    if not result or not result[1]:
        return {"error":"unresolved_silhouette"}
    nodes,edges = result
    adj = _adjacency(len(nodes),edges)
    edt = ndimage.distance_transform_edt(mask)
    # Thinning a square cut can produce two tiny corner spurs. The long
    # incoming shaft supplies the tangent at this single physical endpoint.
    discard=set()
    for i,arms in enumerate(adj):
        if len(arms)<3:continue
        x,y=nodes[i]
        short=[j for j,line in arms if len(adj[j])==1 and _length(line)[-1]<2*edt[int(y),int(x)]+1]
        if len(short)<len(arms):
            discard.update(short)
    if discard:
        keep=[i for i in range(len(nodes)) if i not in discard]
        ids={i:k for k,i in enumerate(keep)}
        nodes=[nodes[i] for i in keep]
        edges={(ids[i],ids[j]):line for (i,j),line in edges.items() if i in ids and j in ids}
        adj=_adjacency(len(nodes),edges)
    leaves = [i for i,items in enumerate(adj) if len(items)==1]
    endpoint = {}
    for i in leaves:
        line = adj[i][0][1]
        length = _length(line)[-1]
        t = min(length*.2,max(3,edt[int(nodes[i][1]),int(nodes[i][0])]*1.5))
        q,w,tangent = _measure(alpha,edt,line,t)
        endpoint[i]=(q,w,_unit(_sample(line,_length(line),min(length,max(6,2*w)))-nodes[i]))
    label = lambda i: int(labels[int(nodes[i][1]),int(nodes[i][0])])
    gaps = []
    if components>1:
        candidates={i:[] for i in leaves}
        for i,j in combinations(leaves,2):
            if label(i)==label(j):
                continue
            _,w1,d1=endpoint[i]
            _,w2,d2=endpoint[j]
            vec=nodes[j]-nodes[i]
            distance=np.linalg.norm(vec)
            bound=min(48,max(9,4*max(w1,w2))) if max_gap is None else max_gap
            if (distance<=bound and min(w1,w2)/max(w1,w2)>.48 and
                np.dot(-d1,_unit(vec))>.88 and np.dot(d2,_unit(vec))>.88):
                candidates[i].append(j)
                candidates[j].append(i)
        for i,links in candidates.items():
            if len(links)==1 and i<links[0] and candidates[links[0]]==[i]:
                j=links[0]
                edges[i,j]=np.array([nodes[i],nodes[j]])
                gaps.append((i,j))
        if len(gaps)!=components-1:
            return {"error":"ambiguous_disconnected_parts","components":components,"matched_gaps":len(gaps)}
    adj=_adjacency(len(nodes),edges)
    tips=[i for i in leaves if len(adj[i])==1]
    if not tips or len(edges)!=len(nodes)-1:
        return {"error":"unresolved_branch_topology"}
    if root_hint is not None:
        hint=np.asarray(root_hint,dtype=float)-origin
        if hint.shape!=(2,) or not np.isfinite(hint).all():
            raise ValueError("root_hint must be a finite comp point")
        # An attachment can sit on the trunk or at the junction of a streamer.
        real_edges=[e for e in edges if e not in gaps]
        delta,edge,index=min((float(np.linalg.norm(line-hint,axis=1).min()),e,
                              int(np.linalg.norm(line-hint,axis=1).argmin()))
                             for e in real_edges for line in [edges[e]])
        line=edges[edge]; x,y=line[index]
        radius=edt[int(y),int(x)]
        if delta>max(6,2*radius):
            return {"error":"root_hint_outside_visible_attachment"}
        nearest=min(range(len(nodes)),key=lambda i:np.linalg.norm(nodes[i]-line[index]))
        if np.linalg.norm(nodes[nearest]-line[index])<=max(3,radius*1.5):
            root=nearest
        else:
            root=len(nodes);nodes.append(line[index])
            del edges[edge]
            edges[edge[0],root]=line[:index+1]
            edges[root,edge[1]]=line[index:]
            adj=_adjacency(len(nodes),edges)
    else:
        ranked=sorted(tips,key=lambda i:endpoint[i][1],reverse=True)
        if len(ranked)<2 or endpoint[ranked[0]][1]<1.25*endpoint[ranked[1]][1]:
            return {"error":"root_hint_required","candidate_ends":[(nodes[i]+origin).tolist() for i in ranked]}
        root=ranked[0]
    gap_mate={a:b for i,j in gaps for a,b in ((i,j),(j,i))}
    centers, widths, cut_edges={},{},{}
    for i,arms in enumerate(adj):
        if len(arms)==1:
            line=arms[0][1]
            length=_length(line)[-1]
            centers[i],widths[i],_=_measure(alpha,edt,line,min(length*.25,max(1.25,endpoint[i][1]*.65)))
        elif len(arms)>=3:
            # Fit the intersecting local centerlines outside the overlap at the fork.
            matrices=[]; targets=[]; local=[]
            for _,line in arms:
                length=_length(line)[-1]
                offset=min(length*.2,max(5,2.5*edt[int(nodes[i][1]),int(nodes[i][0])]))
                p,w,_=_measure(alpha,edt,line,offset)
                q,_,_=_measure(alpha,edt,line,min(length,offset+max(4,w)))
                v=_unit(q-p)
                normal=np.eye(2)-np.outer(v,v)
                matrices.append(normal);targets.append(normal@p);local.append(w)
            fit=np.linalg.lstsq(np.vstack(matrices),np.concatenate(targets),rcond=None)[0]
            width=max(local)
            centers[i]=fit if np.linalg.norm(fit-nodes[i])<=width and ndimage.map_coordinates(alpha,[[fit[1]-.5],[fit[0]-.5]],order=1)[0]>=threshold else nodes[i]
            widths[i]=width
        elif i in gap_mate:
            # Each side is a real ink anchor. Measure on the visible arm,
            # excluding the synthetic edge across transparent pixels.
            line=next(line for j,line in arms if j!=gap_mate[i])
            length=_length(line)[-1]
            reach=min(length*.22,max(4.,endpoint[i][1]))
            a,width,_=_measure(alpha,edt,line,reach)
            b,_,_=_measure(alpha,edt,line,min(length,2*reach))
            outward=_unit(a-b)
            steps=np.arange(0,3*reach+6,.25)
            ray=a+steps[:,None]*outward
            sample_at=(ray[:,1]-.5,ray[:,0]-.5)
            coverage=ndimage.map_coordinates(alpha,sample_at,order=1,output=float)
            on_part=ndimage.map_coordinates(labels,sample_at,order=0)==label(i)
            outside=np.flatnonzero((coverage<coverage[0]*.5)|~on_part)
            if not len(outside) or outside[0]==0:
                return {"error":"gap_edge_unresolved"}
            edge_distance=steps[outside[0]]-.125
            cut_edges[i]=a+edge_distance*outward
            inset=min(2.,max(1.,width*.24))
            center,width=_section(alpha,cut_edges[i]-inset*outward,outward,max(4,math.ceil(1.3*width)))
            x,y=np.floor(center).astype(int)
            if not (0<=y<mask.shape[0] and 0<=x<mask.shape[1] and labels[y,x]==label(i)):
                return {"error":"gap_anchor_not_on_its_component"}
            centers[i],widths[i]=center,width
        elif i==root:
            visible=next(line for j,line in arms if (i,j) not in gaps and (j,i) not in gaps)
            centers[i],widths[i],_=_measure(alpha,edt,visible,0)
    # Subdivide actual ink paths only. A virtual edge across a gap never gets a pin.
    interior={edge:[] for edge in edges}
    slots=max(0,int(pin_count)-len(centers)+len(gap_mate)-int(root in gap_mate))
    for _ in range(slots):
        options=[]
        for edge,line in edges.items():
            if edge in gaps:
                continue
            length=_length(line)[-1]
            left=0
            for right in sorted(interior[edge])+[length]:
                options.append((right-left,edge,(left+right)/2))
                left=right
        if not options:break
        span,edge,t=max(options)
        if span<6:break
        interior[edge].append(t)
    pins=[];visited=set();node_pins={}
    def emit(p,w,role,parent):
        pins.append({"index":len(pins),"role":role,"parent":parent,"local_width":round(float(w),3),
                     "comp_position":np.round(p+origin,3).tolist()})
        return len(pins)-1
    queue=deque([(root,None)])
    while queue:
        i,parent=queue.popleft()
        if i in visited:return {"error":"cyclic_branch_topology"}
        visited.add(i)
        if i in centers:
            role="root" if i==root else ("tip" if len(adj[i])==1 else "junction")
            if i in gap_mate and i!=root:
                role="gap_far" if gap_mate[i] in visited else "gap_near"
            parent=emit(centers[i],widths[i],role,parent)
            if i in cut_edges:
                pins[parent]["cut_edge"]=np.round(cut_edges[i]+origin,3).tolist()
            node_pins[i]=parent
        for j,line in sorted(adj[i],key=lambda x:x[0]):
            if j in visited:continue
            edge=(i,j) if (i,j) in edges else (j,i)
            along=sorted(interior[edge])
            if edge!=(i,j):along=sorted(_length(line)[-1]-t for t in along)
            prev=parent
            for t in along:
                p,w,_=_measure(alpha,edt,line,t)
                prev=emit(p,w,"shaft",prev)
            queue.append((j,prev))
    if len(visited)!=len(nodes):return {"error":"disconnected_branch_topology"}
    ink_rows,ink_cols=np.nonzero(alpha)
    extent=max(np.ptp(ink_rows),np.ptp(ink_cols))+1
    structural_widths=[w for node,w in widths.items() if node not in gap_mate] or list(widths.values())
    margin=max(7., min(.055*extent,3*float(np.median(structural_widths))+12))
    polygon=_protection(alpha,nodes,gaps,margin) if gaps else None
    return {"pins":pins,"root_source":"hint" if root_hint is not None else "taper",
            "components":int(components),"gaps":[[(nodes[i]+origin).tolist(),(nodes[j]+origin).tolist()] for i,j in gaps],
            "gap_pin_pairs":[sorted([node_pins[i],node_pins[j]]) for i,j in gaps],
            "mask_clearance":round(margin,2) if gaps else None,"protection_polygon":(polygon+origin).tolist() if gaps else []}
