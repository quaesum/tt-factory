"""Optional CPU face detection using OpenCV's bundled Haar cascade."""
from pathlib import Path
from asr_worker import serve

class CVWorker:
    def __init__(self): self.detector=None
    def handle(self,operation,payload):
        if operation=='health': return {'model_state':'loaded' if self.detector is not None else 'unloaded'}
        if operation in ('shutdown','unload'): self.detector=None; return {'model_state':'unloaded'}
        if operation not in ('load','track'): raise ValueError('Неизвестная CV операция')
        import cv2
        cv2.setNumThreads(2)
        if self.detector is None:
            if payload.get('device','auto') not in ('auto','cpu'): raise ValueError('Этот CV-детектор поддерживает только CPU')
            self.detector=cv2.CascadeClassifier(str(Path(cv2.data.haarcascades)/'haarcascade_frontalface_default.xml'))
            if self.detector.empty(): raise ValueError('Отсутствует bundled Haar cascade')
        if operation=='load': return {'model_state':'loaded','device':'cpu'}
        cap=cv2.VideoCapture(payload['source']);detections=[]
        try:
            width=int(cap.get(cv2.CAP_PROP_FRAME_WIDTH));height=int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT));fps=cap.get(cv2.CAP_PROP_FPS)
            t=payload['start']
            while t<payload['end']:
                cap.set(cv2.CAP_PROP_POS_MSEC,t*1000);ok,frame=cap.read()
                if not ok: break
                ratio=min(1,640/max(width,height));small=cv2.resize(frame,None,fx=ratio,fy=ratio)
                faces=self.detector.detectMultiScale(cv2.cvtColor(small,cv2.COLOR_BGR2GRAY),scaleFactor=1.1,minNeighbors=5,minSize=(30,30))
                detections.append({'time':round(t-payload['start'],3),'faces':[[float(v)/ratio for v in r] for r in faces]});t+=.5
        finally: cap.release()
        from clip_render import crop_trajectory
        return crop_trajectory(detections,width,height,fps)

if __name__=='__main__': serve(CVWorker())
