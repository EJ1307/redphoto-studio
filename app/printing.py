"""Sending print files to the printer.

Modes (Settings > Printing):
- spooler: a normal Windows printer, through tools/print_image.ps1. The print job's name carries the bill number,
  so it shows in the printer queue.
- hotfolder: many photo printers (DNP, Mitsubishi, Fujifilm, Epson SureLab) come with software that prints every
  picture dropped in a folder. "{size}" in the folder path becomes the print size (6x4, 8x10 ...). File names start
  with the bill number.
- folder: no printer, the files are only saved (for digital only studios and for trying the system).
"""
import json
import os
import shutil
import time
import subprocess

from .common import OUTBOX, PRINT_SIZES, TOOLS, log, settings

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0


class PrintError(RuntimeError):
    pass


class PrintUnsure(RuntimeError):
    """The printer may or may not have taken the job (it timed out). A person must say."""


def _ps(args, timeout=120):
    exe = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    return subprocess.run([exe, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass'] + args, capture_output=True,
                          text=True, encoding='utf-8', errors='replace', timeout=timeout, creationflags=NO_WINDOW)


def list_printers():
    try:
        r = _ps(['-Command', 'Get-Printer | Select-Object Name, PrinterStatus, PortName | ConvertTo-Json -Compress'], 60)
        d = json.loads(r.stdout or '[]')
        d = d if isinstance(d, list) else [d]
        return [{'name': p.get('Name'), 'status': str(p.get('PrinterStatus')), 'port': p.get('PortName')} for p in d if p.get('Name')]
    except Exception as e:
        log.info('printer list failed: %s', e)
        return []


def _safe(s):
    return ''.join(c if c.isalnum() or c in '-_' else '_' for c in str(s))[:60]


def send(file, size, copies, doc_name):
    """Prints one file. Returns a short text for the log. Raises PrintError."""
    st = settings()['printing']
    mode = st.get('mode', 'spooler')
    copies = max(1, int(copies or 1))
    if mode == 'hotfolder':
        folder = (st.get('hot_folder') or '').replace('{size}', size)
        if not folder:
            raise PrintError('no print hot folder set (Settings > Printing)')
        os.makedirs(folder, exist_ok=True)
        base = os.path.splitext(os.path.basename(file))[0]
        for c in range(copies):
            dest = os.path.join(folder, f'{base}{"" if copies == 1 else f"_copy{c + 1}"}.jpg')
            tmp = dest + '.part'
            shutil.copyfile(file, tmp)
            os.replace(tmp, dest)
        return f'{copies} file(s) to {folder}'
    if mode == 'folder':
        dest_dir = os.path.join(OUTBOX, 'prints')
        os.makedirs(dest_dir, exist_ok=True)
        for c in range(copies):
            shutil.copyfile(file, os.path.join(dest_dir, f'{os.path.splitext(os.path.basename(file))[0]}_c{c + 1}.jpg'))
        return f'saved {copies} to {dest_dir}'
    # spooler. No printer chosen, or only a printer that saves a file and asks where (Microsoft Print to PDF, XPS,
    # OneNote, Fax): never send to it by surprise, Windows would pop up a "Save Print Output As" window for every print
    # (18 Dec 2026, the owner: "why are multiple popups coming"). The print is saved instead and the staff are told.
    pdf_dir = None
    chosen = (st.get('printer') or '').strip()
    if chosen and is_pdf(chosen):     # Print to PDF chosen on purpose: the PDF is saved by itself, no window
        pdf_dir = st.get('print_to_file_dir') or pdf_folder()
    elif not chosen and is_pdf(default_printer()) and st.get('print_to_file_dir'):
        pdf_dir = st['print_to_file_dir']    # nothing chosen, Windows' default is Print to PDF and a folder is set
    elif not chosen or not virtual_ok(chosen, st):
        # no printer chosen: never send to Windows' default printer by surprise, real or not
        dest_dir = os.path.join(OUTBOX, 'prints')
        os.makedirs(dest_dir, exist_ok=True)
        for c in range(copies):
            shutil.copyfile(file, os.path.join(dest_dir, f'{os.path.splitext(os.path.basename(file))[0]}_c{c + 1}.jpg'))
        return f'saved {copies} to {dest_dir} (no photo printer chosen in Settings, Printing)'
    if size in PRINT_SIZES:
        w, h = PRINT_SIZES[size]
    else:
        w, h = 4.0, 6.0
    args = ['-File', os.path.join(TOOLS, 'print_image.ps1'), '-File', file, '-DocName', doc_name[:120],
            '-Copies', str(copies), '-WidthIn', str(w), '-HeightIn', str(h)]
    if st.get('printer'):
        args += ['-Printer', st['printer']]
    paper = (st.get('paper_names') or {}).get(size)
    if paper:
        args += ['-PaperName', paper]
    if st.get('borderless', True):
        args += ['-Borderless']
    if pdf_dir:      # only a PDF printer writes to a file; a real printer always prints on paper
        os.makedirs(pdf_dir, exist_ok=True)
        args += ['-ToFile', os.path.join(pdf_dir, _safe(doc_name) + '.pdf')]
    try:
        r = _ps(args, 180)
    except subprocess.TimeoutExpired:
        raise PrintUnsure('the printer did not answer in 3 minutes; it may have printed')
    out = (r.stdout or '').strip().splitlines()
    line = out[-1] if out else (r.stderr or '').strip()[-200:]
    if r.returncode != 0 or not line.startswith('OK'):
        raise PrintError(line.replace('ERROR ', '') or f'print failed ({r.returncode})')
    return line[3:]


def printer_problem():
    """None when the chosen printer looks fine, else a short reason (for the health page)."""
    st = settings()['printing']
    if st.get('mode') != 'spooler':
        folder = (st.get('hot_folder') or '').replace('{size}', '')
        if st.get('mode') == 'hotfolder' and not folder:
            return 'no print hot folder set'
        return None
    names = list_printers()
    if not names:
        return 'no printers found on this PC'
    want = st.get('printer')
    if not want:
        return 'no printer chosen (Settings > Printing)'
    for p in names:
        if p['name'] == want:
            if p['status'] not in ('0', 'Normal', 'Idle', 'Printing', '3', '4'):
                return f'printer says {p["status"]}'
            return None
    return f'printer "{want}" not found'


VIRTUAL = ('print to pdf', 'adobe pdf', 'pdf24', 'cutepdf', 'pdfcreator', 'foxit pdf', 'nitro pdf', 'bullzip', 'dopdf',
           'novapdf', 'microsoft xps', 'xps document', 'onenote', 'fax', 'send to')


def _virtual(name):
    # a file printer by its name; a photo printer that only has "pdf" somewhere in its name ("Canon PDF-ready Photo")
    # is a real printer
    name = (name or '').strip().lower()
    return bool(name) and (any(v in name for v in VIRTUAL) or name.endswith(' pdf') or name == 'pdf')


def default_printer():
    """Windows' default printer, or '' (asked once a minute at most)."""
    now = time.time()
    if now - _dp[1] > 60:
        try:
            r = subprocess.run(['powershell', '-NoProfile', '-Command', "(Get-CimInstance Win32_Printer | Where-Object Default).Name"],
                               capture_output=True, text=True, timeout=20, creationflags=0x08000000 if os.name == 'nt' else 0)
            _dp[0] = (r.stdout or '').strip()
        except Exception:
            _dp[0] = ''
        _dp[1] = now
    return _dp[0]


_dp = ['', 0.0]


def virtual_ok(name, st=None):
    """True when printing to this printer is safe to do by itself: a real printer, or a file printer the studio set a
    folder for (print_to_file_dir). False for none at all, or a printer that would ask where to save."""
    name = (name or '').strip().lower()
    if not name:
        return False
    if _virtual(name):
        return bool((st or {}).get('print_to_file_dir'))
    return True


def is_pdf(name):
    """A printer that makes a file instead of paper (and would ask where to save it)."""
    return _virtual(name)


def pdf_folder():
    """Where PDF prints and slips go when Print to PDF is chosen and no folder is set (18 Dec 2026, the owner: "print
    to PDF should also be an option")."""
    from .common import HOME
    return os.path.join(HOME, 'PDF prints')
