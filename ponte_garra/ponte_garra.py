"""Ponte USB -> rede para a garra Robotiq.

Roda no computador onde o USB da Robotiq Wrist Camera está conectado.
Abre a serial da câmera (115200 8N1) e repassa os bytes, sem alterar,
para um cliente TCP (o AEGIS, em outro computador da mesma rede).

    python ponte_garra.py              # detecta a COM da câmera, porta TCP 5020
    python ponte_garra.py --com COM4 --porta 5020

No AEGIS, em Configurações > Garra > Garra remota, informe o IP deste
computador (ou IP:porta, se mudar a porta).

Se a câmera reiniciar o USB (acontece alguns segundos depois da porta
abrir), a ponte reabre a serial sozinha e mantém o cliente conectado.
"""

from __future__ import annotations

import argparse
import socket
import threading
import time

import serial
from serial.tools import list_ports

VID_CAMERA = 0x16D0
PID_CAMERA = 0x0BC3
PORTA_TCP = 5020


def log(msg: str):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def detectar_com() -> str | None:
    for p in list_ports.comports():
        if p.vid == VID_CAMERA and p.pid == PID_CAMERA:
            return p.device
    return None


def ips_locais() -> list[str]:
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:  # IP da interface que sai para a rede (não envia nada)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


class Serial:
    """Serial que se reabre sozinha quando o USB some."""

    def __init__(self, com: str | None):
        self.com_fixa = com
        self.ser: serial.Serial | None = None
        self.lock = threading.Lock()

    def abrir(self, parar: threading.Event) -> serial.Serial | None:
        with self.lock:
            if self.ser is not None and self.ser.is_open:
                return self.ser
        avisou = False
        while not parar.is_set():
            com = self.com_fixa or detectar_com()
            if com:
                try:
                    ser = serial.serial_for_url(com, 115200, bytesize=8, parity=serial.PARITY_NONE,
                                        stopbits=1, timeout=0.02, write_timeout=0.5)
                    with self.lock:
                        self.ser = ser
                    log(f"Serial aberta em {com}.")
                    return ser
                except (serial.SerialException, OSError) as e:
                    if not avisou:
                        log(f"Não abriu {com} ({e}); tentando de novo...")
                        avisou = True
            elif not avisou:
                log("Câmera do punho (USB 16D0:0BC3) não encontrada; aguardando...")
                avisou = True
            time.sleep(0.5)
        return None

    def falhou(self):
        with self.lock:
            if self.ser is not None:
                try:
                    self.ser.close()
                except Exception:
                    pass
                self.ser = None
        log("Serial caiu (USB reiniciou?); reabrindo...")


def atender(cliente: socket.socket, end, porta_serial: Serial):
    log(f"AEGIS conectado de {end[0]}:{end[1]}.")
    cliente.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    cliente.settimeout(0.2)
    fim = threading.Event()

    def serial_para_rede():
        while not fim.is_set():
            ser = porta_serial.abrir(fim)
            if ser is None:
                return
            try:
                dados = ser.read(ser.in_waiting or 1)
            except (serial.SerialException, OSError):
                porta_serial.falhou()
                continue
            if dados:
                try:
                    cliente.sendall(dados)
                except OSError:
                    fim.set()

    t = threading.Thread(target=serial_para_rede, daemon=True)
    t.start()
    try:
        while not fim.is_set():
            try:
                dados = cliente.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not dados:
                break
            ser = porta_serial.abrir(fim)
            if ser is None:
                break
            try:
                ser.write(dados)
            except (serial.SerialException, OSError):
                porta_serial.falhou()
    finally:
        fim.set()
        t.join(timeout=1)
        cliente.close()
        log("AEGIS desconectado.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--com", help="COM da câmera (padrão: detectar pelo USB 16D0:0BC3)")
    ap.add_argument("--porta", type=int, default=PORTA_TCP, help=f"porta TCP (padrão {PORTA_TCP})")
    args = ap.parse_args()

    porta_serial = Serial(args.com)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", args.porta))
    srv.listen(1)
    ips = ", ".join(ips_locais()) or "(veja com ipconfig)"
    log(f"Ponte da garra aguardando o AEGIS na porta TCP {args.porta}.")
    log(f"IP(s) deste computador: {ips}")
    log("No AEGIS: Configurações > Garra > Garra remota = um desses IPs. Ctrl+C encerra.")
    porta_serial.abrir(threading.Event())
    srv.settimeout(1.0)  # deixa o Ctrl+C funcionar no Windows
    try:
        while True:
            try:
                cliente, end = srv.accept()
            except socket.timeout:
                continue
            cliente.settimeout(None)
            atender(cliente, end, porta_serial)  # um AEGIS por vez
    except KeyboardInterrupt:
        log("Encerrando.")
    finally:
        srv.close()


if __name__ == "__main__":
    main()
