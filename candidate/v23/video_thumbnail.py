"""Single-flight Qt video frame extraction; isolated player/sink per job."""
from PySide6.QtCore import QObject, QTimer, QUrl
from PySide6.QtMultimedia import QMediaPlayer, QVideoSink

class VideoThumbnail(QObject):
    def __init__(self,parent=None):
        super().__init__(parent); self.active=None
    def cancel(self):
        player=self.active
        if player is None:return
        self.active=None
        for timer in player.findChildren(QTimer):timer.stop()
        player.stop();player.setSource(QUrl());player.deleteLater()
    def request(self,path,done):
        if self.active is not None:return False
        player=QMediaPlayer(self);sink=QVideoSink(player);timer=QTimer(player);timer.setSingleShot(True);self.active=player
        player.setVideoSink(sink)
        def finish(img=None):
            if self.active is not player:return
            self.active=None;timer.stop();player.stop();player.setSource(QUrl());player.deleteLater();done(img)
        def frame(f):
            if self.active is not player or not f.isValid():return
            img=f.toImage()
            if not img.isNull():
                from PySide6.QtCore import Qt
                finish(img.scaled(256,256,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
        sink.videoFrameChanged.connect(frame);player.errorOccurred.connect(lambda *_:finish());timer.timeout.connect(finish);timer.start(8000);player.setSource(QUrl.fromLocalFile(str(path)));player.play();return True
