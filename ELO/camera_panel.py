"""Painel de vídeo USB embutido na interface AEGIS."""

import numpy as np
from PySide6.QtCore import QRectF, QSettings, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QMediaDevices, QVideoSink
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget,
)


def tabela_brilho(brilho: int) -> np.ndarray | None:
    """Tabela de 256 tons que clareia as sombras (gama) sem estourar o claro.

    brilho 0 = imagem original; 100 = sombras bem mais claras. A câmera do
    punho só tem exposição automática, que escurece a garra quando o fundo
    (a bancada) está claro; por isso o ajuste é feito na imagem.
    """
    if brilho <= 0:
        return None
    b = min(brilho, 100) / 100
    gama = 1 / (1 + 1.6 * b)          # 100 % -> gama 0,38
    ganho = 1 + 0.25 * b
    x = np.arange(256) / 255
    return np.clip(255 * ganho * x ** gama, 0, 255).astype(np.uint8)


class VideoView(QWidget):
    """Mostra o último quadro mantendo a proporção, com fundo e borda do tema."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.imagem = None

    def mostrar(self, imagem):
        self.imagem = imagem
        self.update()

    def limpar(self):
        self.imagem = None
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        area = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        moldura = QPainterPath()
        moldura.addRoundedRect(area, 10, 10)
        p.fillPath(moldura, QColor("#07170F"))
        if self.imagem is not None and not self.imagem.isNull():
            p.save()
            p.setClipPath(moldura)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            tam = self.imagem.size().scaled(self.size(), Qt.KeepAspectRatio)
            x = (self.width() - tam.width()) / 2
            y = (self.height() - tam.height()) / 2
            p.drawImage(QRectF(x, y, tam.width(), tam.height()), self.imagem)
            p.restore()
        p.setPen(QPen(QColor("#214832"), 1))
        p.drawPath(moldura)


class CameraPanel(QFrame):
    """Exibe uma câmera selecionada pelo usuário, sem abrir vídeo ao iniciar o app."""

    expandRequested = Signal(object)

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName("softPanel")
        self.devices = []
        self.camera = None
        self.capture_session = None
        self.video_sink = None
        self._config = QSettings("ELO", "AEGIS")
        self._chave_brilho = f"camera/{title}/brilho"
        # A câmera da garra costuma ficar escura sobre a bancada clara.
        padrao = 40 if "garra" in title.lower() else 0
        self._lut = None
        self.media_devices = QMediaDevices(self)
        self.media_devices.videoInputsChanged.connect(self.refresh_devices)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 11, 12, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        self.title_label = QLabel(title)
        header.addWidget(self.title_label, 1)
        self.refresh_button = QPushButton("Atualizar câmeras")
        self.refresh_button.clicked.connect(self.refresh_devices)
        header.addWidget(self.refresh_button)
        layout.addLayout(header)

        controls = QHBoxLayout()
        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(150)
        # Nomes longos de câmera não podem alargar a tela inteira.
        self.device_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.device_combo.setMinimumContentsLength(12)
        self.start_button = QPushButton("Abrir câmera")
        self.start_button.setObjectName("primary")
        self.start_button.clicked.connect(self.start_camera)
        self.expand_button = QPushButton("Ampliar")
        self.expand_button.clicked.connect(lambda: self.expandRequested.emit(self))
        self.stop_button = QPushButton("Fechar")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_camera)
        controls.addWidget(self.device_combo, 1)
        controls.addWidget(self.start_button)
        controls.addWidget(self.expand_button)
        controls.addWidget(self.stop_button)
        layout.addLayout(controls)

        self.video_widget = VideoView()
        self.video_widget.setMinimumHeight(200)
        layout.addWidget(self.video_widget, 1)

        self.brilho_linha = QWidget()
        brilho = QHBoxLayout(self.brilho_linha)
        brilho.setContentsMargins(0, 0, 0, 0)
        brilho.addWidget(QLabel("Brilho"))
        self.brilho_slider = QSlider(Qt.Horizontal)
        self.brilho_slider.setRange(0, 100)
        self.brilho_slider.setToolTip("Clareia as partes escuras da imagem (0 = original).")
        self.brilho_valor = QLabel()
        self.brilho_valor.setObjectName("muted")
        self.brilho_valor.setFixedWidth(42)
        self.brilho_slider.valueChanged.connect(self._brilho_alterado)
        brilho.addWidget(self.brilho_slider, 1)
        brilho.addWidget(self.brilho_valor)
        layout.addWidget(self.brilho_linha)
        try:
            inicial = int(self._config.value(self._chave_brilho, padrao))
        except (TypeError, ValueError):
            inicial = padrao
        self.brilho_slider.setValue(inicial)
        self._brilho_alterado(self.brilho_slider.value())

        self.status_label = QLabel("Câmera fechada • selecione um dispositivo USB")
        self.status_label.setObjectName("muted")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self._normal_video_minimum = 200
        self.refresh_devices()

    def set_focus_mode(self, mode):
        """Ajusta o painel para ocupar a tela ou aparecer em uma janela PiP."""
        compact = mode == "pip"
        self.refresh_button.setVisible(not compact)
        self.status_label.setVisible(not compact)
        self.brilho_linha.setVisible(not compact)
        self.video_widget.setMinimumHeight(120 if compact else self._normal_video_minimum)
        if mode == "main":
            self.expand_button.setText("Voltar")
        else:
            self.expand_button.setText("Ampliar")

    def restore_normal_mode(self):
        self.set_focus_mode("normal")

    def refresh_devices(self):
        selected_id = self.device_combo.currentData()
        self.devices = list(QMediaDevices.videoInputs())
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        for device in self.devices:
            self.device_combo.addItem(device.description(), bytes(device.id()))
        if selected_id is not None:
            index = self.device_combo.findData(selected_id)
            if index >= 0:
                self.device_combo.setCurrentIndex(index)
        self.device_combo.blockSignals(False)

        has_devices = bool(self.devices)
        self.device_combo.setEnabled(has_devices and self.camera is None)
        self.start_button.setEnabled(has_devices and self.camera is None)
        if not has_devices:
            self.status_label.setText(
                "Nenhuma câmera encontrada. Conecte a webcam/câmera USB e atualize a lista."
            )
        elif self.camera is None:
            self.status_label.setText("Câmeras encontradas • selecione uma e clique em Abrir câmera")

    def start_camera(self):
        index = self.device_combo.currentIndex()
        if index < 0 or index >= len(self.devices):
            self.status_label.setText("Selecione uma câmera disponível.")
            return

        try:
            device = self.devices[index]
            camera = QCamera(device, self)
            session = QMediaCaptureSession(self)
            session.setCamera(camera)
            sink = QVideoSink(self)
            sink.videoFrameChanged.connect(self._novo_quadro)
            session.setVideoOutput(sink)
            self.video_sink = sink
            camera.errorOccurred.connect(self._camera_error)
            camera.activeChanged.connect(self._camera_active_changed)
            self.camera = camera
            self.capture_session = session
            camera.start()
            self.device_combo.setEnabled(False)
            self.refresh_button.setEnabled(False)
            self.start_button.setEnabled(False)
            self.stop_button.setEnabled(True)
            self.status_label.setText(f"Abrindo: {device.description()}")
        except Exception as error:
            self.status_label.setText(f"Não foi possível abrir a câmera: {str(error)[:120]}")

    def _brilho_alterado(self, valor):
        self._lut = tabela_brilho(valor)
        self.brilho_valor.setText(f"{valor} %")
        self._config.setValue(self._chave_brilho, valor)

    def _novo_quadro(self, quadro):
        imagem = quadro.toImage()
        if imagem.isNull():
            return
        if self._lut is not None:
            imagem = imagem.convertToFormat(QImage.Format_RGB888)
            w, h, linha = imagem.width(), imagem.height(), imagem.bytesPerLine()
            pixels = np.frombuffer(imagem.constBits(), np.uint8).reshape(h, linha)[:, :w * 3]
            clara = np.ascontiguousarray(self._lut[pixels])
            imagem = QImage(clara.data, w, h, w * 3, QImage.Format_RGB888).copy()
        self.video_widget.mostrar(imagem)

    def _camera_error(self, error, description):
        if error:
            self.status_label.setText(
                f"Falha na câmera: {description or 'verifique a permissão do Windows e o cabo USB.'}"
            )

    def _camera_active_changed(self, active):
        if active:
            self.status_label.setText("Câmera ativa • vídeo exibido nesta tela")

    def stop_camera(self):
        camera, self.camera = self.camera, None
        session, self.capture_session = self.capture_session, None
        sink, self.video_sink = self.video_sink, None
        if sink is not None:
            sink.videoFrameChanged.disconnect(self._novo_quadro)
            sink.deleteLater()
        self.video_widget.limpar()
        if camera is not None:
            camera.stop()
            camera.deleteLater()
        if session is not None:
            session.deleteLater()
        self.device_combo.setEnabled(bool(self.devices))
        self.refresh_button.setEnabled(True)
        self.start_button.setEnabled(bool(self.devices))
        self.stop_button.setEnabled(False)
        self.status_label.setText("Câmera fechada")

    def closeEvent(self, event):
        self.stop_camera()
        super().closeEvent(event)
