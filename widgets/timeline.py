from PySide6.QtWidgets import QWidget, QScrollArea, QVBoxLayout
from PySide6.QtCore import Qt, Signal, QRectF, QRect, QSize
from PySide6.QtGui import QPainter, QColor, QPen
from core.editing import duration
from PySide6.QtWidgets import (
    QWidget,
    QScrollArea,
    QVBoxLayout,
    QSizePolicy,
    QFrame
)

class Canvas(QWidget):
    seekRequested = Signal(int)
    editRequested = Signal(object)
    mediaDropped = Signal(int, int)
    selected = Signal(str)
    def __init__(self, project):
        super().__init__(); self.project=project; self.t=0; self.pps=60; self.selection=''; self.drag=None
        self.setMinimumHeight(150); self.setAcceptDrops(True); self.setMouseTracking(True)
    def x(self,t): return 80+t*self.pps/1000
    def time_at(self,x): return max(0,min(duration(self.project),round((x-80)*1000/self.pps)))
    def clips(self):
        start=0
        for i,c in enumerate(self.project['clips']):
            end=start+c['out']-c['in']; yield i,c,start,end; start=end
    def refresh(self):
        width = max(
            400,
            int(self.x(duration(self.project)) + 200)
        )

        self.setMinimumWidth(width)
        self.resize(width, self.height())
        self.update()
    def set_time(self,t):
        old=int(self.x(self.t)); self.t=t; new=int(self.x(t))
        for x in (old,new): self.update(QRect(x-7,0,15,self.height()))
    def paintEvent(self,e):
        p=QPainter(self); p.fillRect(e.rect(),QColor('#171717')); r=e.rect()
        step=next((s for s in (1,2,5,10,15,30,60,120,300,600,1800) if s*self.pps>=65),3600)
        first=max(0,int((r.left()-80)/self.pps/step)*step)
        last=max(0,int((r.right()-80)/self.pps)+step)
        p.setPen(QColor('#888888'))
        for s in range(first,last+1,step):
            x=int(self.x(s*1000)); p.drawText(x+3,14,f'{s//60:02d}:{s%60:02d}'); p.drawLine(x,19,x,27)
        for y,label in ((32,'VIDEO'),(88,'AUDIO')):
            p.fillRect(QRectF(0,y,self.width(),50),QColor('#202020')); p.setPen(QColor('#999999')); p.drawText(8,y+28,label)
        for i,c,a,b in self.clips():
            rect=QRectF(self.x(a),34,max(1,self.x(b)-self.x(a)),46)
            if not rect.intersects(QRectF(r)): continue
            p.setBrush(QColor('#554626')); p.setPen(QPen(QColor('#EBC451' if c['id']==self.selection else '#78602c'),2 if c['id']==self.selection else 1)); p.drawRoundedRect(rect,3,3)
            p.save(); p.setClipRect(rect); p.setPen(QColor('#F1DDA0')); p.drawText(rect.adjusted(7,0,-7,0),Qt.AlignVCenter,c['name']); p.restore()
        if self.drag and self.drag[0]!='seek':
            p.setPen(QPen(QColor('#ffffff'),2)); x=int(self.drag[-1]); p.drawLine(x,28,x,84)
        x=int(self.x(self.t)); p.setPen(QPen(QColor('#EBC451'),2)); p.drawLine(x,18,x,self.height())
    def mousePressEvent(self,e):
        if e.button()!=Qt.LeftButton:return
        x=e.position().x(); y=e.position().y()
        if 32<=y<=82:
            for i,c,a,b in self.clips():
                if self.x(a)<=x<self.x(b):
                    self.selection=c['id']; self.selected.emit(self.selection)
                    edge=min(7,(self.x(b)-self.x(a))/3)
                    mode='left' if x-self.x(a)<edge else 'right' if self.x(b)-x<edge else 'move'
                    self.drag=(mode,i,x,x); self.update(); return
        self.drag=('seek',); self.seekRequested.emit(self.time_at(x))
    def mouseMoveEvent(self,e):
        if not self.drag:return
        x=e.position().x()
        if self.drag[0]=='seek': self.seekRequested.emit(self.time_at(x))
        else:self.drag=(*self.drag[:3],x); self.update()
    def mouseReleaseEvent(self,e):
        d=self.drag; self.drag=None; self.update()
        if d and d[0]!='seek' and abs(d[3]-d[2])>=4:
            self.editRequested.emit((d[0],d[1],round((d[3]-d[2])*1000/self.pps),self.time_at(d[3])))
    def dragEnterEvent(self,e):
        if e.mimeData().hasFormat('application/x-editor-media'):e.acceptProposedAction()
    def dragMoveEvent(self,e):self.dragEnterEvent(e)
    def dropEvent(self,e):
        if e.mimeData().hasFormat('application/x-editor-media'):
            self.mediaDropped.emit(int(bytes(e.mimeData().data('application/x-editor-media')).decode()),self.time_at(e.position().x()));e.acceptProposedAction()


class Timeline(QScrollArea):

    def __init__(self, project):
        super().__init__()

        self.canvas = Canvas(project)

        # Scroll area settings
        self.setWidgetResizable(False)

        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        self.setSizeAdjustPolicy(
            QScrollArea.SizeAdjustPolicy.AdjustIgnored
        )

        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding
        )

        self.setMinimumWidth(0)
        self.setMinimumHeight(170)

        self.setFrameShape(QFrame.Shape.NoFrame)

        self.setWidget(self.canvas)

        # Existing signals
        self.seekRequested = self.canvas.seekRequested
        self.editRequested = self.canvas.editRequested
        self.mediaDropped = self.canvas.mediaDropped
        self.selected = self.canvas.selected

        self.refresh()

    def sizeHint(self):
        return QSize(600, 180)

    def minimumSizeHint(self):
        return QSize(0, 170)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resize_canvas()

    def resize_canvas(self):

        content_width = int(
            self.canvas.x(
                duration(self.canvas.project)
            ) + 200
        )

        width = max(
            self.viewport().width(),
            content_width
        )

        height = max(
            150,
            self.viewport().height()
        )

        self.canvas.setMinimumWidth(0)
        self.canvas.resize(width, height)

    def set_time(self, t):
        self.canvas.set_time(t)

    def refresh(self):
        self.resize_canvas()
        self.canvas.update()

    def set_zoom(self, v):
        self.canvas.pps = v
        self.refresh()

