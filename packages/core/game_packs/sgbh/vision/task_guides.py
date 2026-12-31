"""Recognize the game's animated pointing hand independently of task type."""
import cv2
import numpy as np


def fingertips(image):
    from game_packs.sgbh.tasks.report.quest import game_sample
    if not isinstance(image, np.ndarray) or image.shape != (846,476,3):
        return
    template = game_sample("guide_palm")[:,:,0]
    mask = cv2.inRange(image,(152,185,232),(215,231,255))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    for i,(x,y,w,h,area) in enumerate(stats[1:],1):
        full = 57 <= w <= 89 and 60 <= h <= 105 and 1400 <= area <= 4200
        clipped = y+h >= len(image)-2 and 35 <= w <= 89 and 22 <= h < 85 and 450 <= area <= 3000
        if not (full or clipped):
            continue
        palm = (labels[y:y+h,x:x+w] == i).astype(np.uint8)*255
        if full:
            cropped = cv2.resize(palm,template.shape[::-1],interpolation=cv2.INTER_AREA)
            score = cv2.matchTemplate(cropped,template,cv2.TM_CCOEFF_NORMED)[0,0]
            if x+w >= image.shape[1]-1 and score < .78:
                # The last column clips the wrist. Preserve aspect ratio,
                # comparing only the visible portion of the silhouette.
                width = round(h*template.shape[1]/template.shape[0])
                if w < width <= 100 and w >= width*.70:
                    partial = cv2.resize(template,(width,h))[:,:w]
                    score = cv2.matchTemplate(palm,partial,cv2.TM_CCOEFF_NORMED)[0,0]
        if clipped and (not full or score < .78):
            # At the bottom HUD the wrist is clipped by the viewport.
            # Compare only the visible upper portion of the original silhouette.
            score = 0
            for width in (60,65,70,73,80,85):
                scaled = cv2.resize(template,(width,round(template.shape[0]*width/template.shape[1])))
                if h >= len(scaled):
                    continue
                visible = scaled[:h]
                cols = np.flatnonzero(visible.max(axis=0)>0)
                if cols.size:
                    visible = visible[:,cols[0]:cols[-1]+1]
                    cropped = cv2.resize(palm,visible.shape[::-1])
                    score = max(score,cv2.matchTemplate(cropped,visible,cv2.TM_CCOEFF_NORMED)[0,0])
        if score >= .78:
            tip = np.where(palm[:5])[1]
            if tip.size:
                yield int(x+np.median(tip)),int(y)


def near_target(image, point, radius=36):
    """A guide can support an already identified control, never authorize a cost."""
    from game_packs.sgbh.policies.gameplay import current_rules
    if not current_rules().guide_target_assist:
        return False
    points = list(fingertips(image))
    return len(points) == 1 and (points[0][0]-point[0])**2+(points[0][1]-point[1])**2 <= radius**2
