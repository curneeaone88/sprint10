# -*- coding: utf-8 -*-
import base64
import hashlib
import hmac
import json
import logging
import os
import subprocess
import tempfile
from datetime import datetime
from email.utils import formatdate

from odoo import models, fields, api, _
from odoo.exceptions import UserError
from odoo.tools import ustr

_logger = logging.getLogger(__name__)

# ----------------------------------------------------------------------
# Mekari API (HMAC) - ISI DI SINI
# Client ID & Secret dibuat di https://developers.mekari.com (akses Jurnal API)
# ----------------------------------------------------------------------
MEKARI_CLIENT_ID = "iYC9r1fOupp2Nluh"
MEKARI_CLIENT_SECRET = "Jtt91IYTyXsOCNw2OPdZDRtDDRNKSK3C"
MEKARI_BASE_URL = "https://api.mekari.com"            # production
# MEKARI_BASE_URL = "https://sandbox-api.mekari.com"  # sandbox / testing
JURNAL_PATH_PREFIX = "/public/jurnal/api/v1"
JURNAL_TIMEOUT = 60  # detik


class _CurlResponse(object):
    """Pengganti sederhana objek response requests."""

    def __init__(self, status_code, headers, text):
        self.status_code = status_code
        self.headers = headers  # key huruf kecil
        self.text = text

    def json(self):
        return json.loads(self.text)


class lot_barang(models.Model):
    _inherit = 'stock.picking'

    x_no_sj_internal = fields.Char(string="No SJ Internal", readonly=True)
    x_note_sjk = fields.Text(string="Note")
    x_sj_supplier = fields.Char(string="Nomor Surat Jalan Supplier")
    x_status_invoice = fields.Selection([('created', 'Created'), ('none', 'Not Yet')],
                                        string='Status Invoice', readonly=True, default='none')

    # ------------------------------------------------------------------
    # Helper Jurnal.ID
    # ------------------------------------------------------------------
    def _mekari_config(self):
        client_id = MEKARI_CLIENT_ID.strip()
        client_secret = MEKARI_CLIENT_SECRET.strip()
        base_url = MEKARI_BASE_URL.strip().rstrip('/')
        if not client_id or not client_secret or client_id.startswith('ISI_'):
            raise UserError(_(u"Credential Mekari belum diisi.\n\n"
                              u"Isi MEKARI_CLIENT_ID dan MEKARI_CLIENT_SECRET di bagian atas "
                              u"file push_invoice_jurnal.py, lalu restart Odoo."))
        return client_id, client_secret, base_url

    def _mekari_headers(self, method, path, body, client_id, client_secret):
        """Header HMAC sesuai https://developers.mekari.com/docs/kb/hmac-authentication

        signing string = "date: <Date>\\n<METHOD> <path+query> HTTP/1.1"
        signature      = base64( HMAC-SHA256(client_secret, signing string) )
        """
        date = formatdate(usegmt=True)  # contoh: Tue, 15 Dec 2026 05:10:00 GMT
        request_line = "%s %s HTTP/1.1" % (method.upper(), path)
        signing_string = "date: %s\n%s" % (date, request_line)
        signature = base64.b64encode(
            hmac.new(client_secret.encode('utf-8'),
                     signing_string.encode('utf-8'),
                     hashlib.sha256).digest()
        ).decode('ascii')

        headers = {
            'Authorization': 'hmac username="%s", algorithm="hmac-sha256", '
                             'headers="date request-line", signature="%s"' % (client_id, signature),
            'Date': date,
            'Content-Type': 'application/json',
            'Accept': 'application/json',
        }
        if body is not None:
            body_bytes = body if isinstance(body, bytes) else body.encode('utf-8')
            headers['Digest'] = 'SHA-256=' + base64.b64encode(
                hashlib.sha256(body_bytes).digest()).decode('ascii')
        return headers

    @staticmethod
    def _jurnal_cut(text, limit=1500):
        text = ustr(text or '')
        return text if len(text) <= limit else text[:limit] + u'\n... (dipotong)'

    def _jurnal_extract_errors(self, result):
        """Ambil pesan error dari body respon Jurnal (format bisa berbeda-beda)."""
        if not isinstance(result, dict):
            return u''
        msgs = []
        for key in ('error_full_messages', 'errors', 'error', 'message', 'messages'):
            val = result.get(key)
            if not val:
                continue
            if isinstance(val, (list, tuple)):
                msgs.extend(ustr(v) for v in val)
            elif isinstance(val, dict):
                for k, v in val.items():
                    msgs.append(u"%s: %s" % (ustr(k), ustr(v)))
            else:
                msgs.append(ustr(val))
        return u"\n".join(u"- %s" % m for m in msgs)

    def _curl_post(self, url, body, headers, label):
        """POST memakai binary curl. Return _CurlResponse(status_code, headers, text)."""
        fd_h, hdr_file = tempfile.mkstemp(prefix='jurnal_h_')
        fd_b, body_file = tempfile.mkstemp(prefix='jurnal_b_')
        os.close(fd_h)
        os.close(fd_b)
        cmd = ['curl', '-sS', '-X', 'POST', url,
               '--max-time', str(JURNAL_TIMEOUT),
               '-D', hdr_file, '-o', body_file,
               '-w', '%{http_code}',
               '-H', 'Expect:',
               '--data-binary', '@-']
        for k, v in headers.items():
            cmd += ['-H', '%s: %s' % (k, v)]

        data = body if isinstance(body, bytes) else body.encode('utf-8')
        try:
            try:
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            except OSError as e:
                raise UserError(_(u"Jurnal.ID (%s): program curl tidak ditemukan di server Odoo."
                                  u"\nInstall dulu: apt-get install curl\n\n%s") % (label, ustr(e)))
            out, err = proc.communicate(data)

            if proc.returncode == 28:
                raise UserError(_(u"Jurnal.ID (%s): tidak ada respon setelah %s detik (timeout).")
                                % (label, JURNAL_TIMEOUT))
            if proc.returncode != 0:
                raise UserError(_(u"Jurnal.ID (%s): gagal terhubung ke server (curl exit %s).\n\n%s")
                                % (label, proc.returncode, ustr(err)))

            with open(hdr_file, 'rb') as f:
                raw_headers = f.read().decode('iso-8859-1')
            with open(body_file, 'rb') as f:
                text = f.read().decode('utf-8', 'replace')
        finally:
            for p in (hdr_file, body_file):
                try:
                    os.remove(p)
                except OSError:
                    pass

        # ambil blok header terakhir (lewati "100 Continue" / redirect)
        blocks = [b for b in raw_headers.replace('\r\n', '\n').split('\n\n') if b.strip()]
        resp_headers = {}
        if blocks:
            for line in blocks[-1].split('\n')[1:]:
                if ':' in line:
                    k, v = line.split(':', 1)
                    k = k.strip().lower()
                    v = v.strip()
                    resp_headers[k] = (resp_headers[k] + ', ' + v) if k in resp_headers else v

        try:
            status = int(ustr(out).strip()[-3:])
        except ValueError:
            status = 0
        return _CurlResponse(status, resp_headers, text)

    def _jurnal_post(self, endpoint, payload, label, accept_status=()):
        """POST ke Jurnal.ID. Return dict respon jika sukses, raise UserError jika gagal.

        accept_status: status HTTP tambahan yang tidak dianggap error (mis. 409).
        Hasilnya diberi key '_http_status' agar pemanggil bisa membedakan.
        """
        client_id, client_secret, base_url = self._mekari_config()
        path = "%s/%s" % (JURNAL_PATH_PREFIX, endpoint)
        url = base_url + path
        body = json.dumps(payload)
        headers = self._mekari_headers('POST', path, body, client_id, client_secret)
        _logger.info("Jurnal.ID [%s] %s -> REQUEST: %s", label, url, body)

        # Dikirim lewat curl, karena WAF Mekari (ESA http_bot_simple) memblokir python-requests
        response = self._curl_post(url, body, headers, label)

        _logger.info("Jurnal.ID [%s] RESPONSE %s: %s", label, response.status_code, response.text)

        try:
            result = response.json()
        except ValueError:
            result = {}

        content_type = response.headers.get('content-type', '') or ''
        if 'text/html' in content_type.lower():
            # Server tidak membalas JSON: halaman maintenance / blokir / URL salah
            import re
            html = response.text or u''
            m = re.search(r'<h1[^>]*>(.*?)</h1>', html, re.S | re.I) \
                or re.search(r'<title[^>]*>(.*?)</title>', html, re.S | re.I)
            title = m.group(1).strip() if m else u'(tanpa judul)'
            # teks halaman tanpa tag, untuk melihat pesan blokir (mis. Incapsula incident ID)
            text = re.sub(r'<(script|style)[^>]*>.*?</\1>', ' ', html, flags=re.S | re.I)
            text = re.sub(r'<[^>]+>', ' ', text)
            text = re.sub(r'\s+', ' ', text).strip()
            interesting = ('server', 'x-cdn', 'x-iinfo', 'via', 'cf-ray',
                           'x-kong-response-latency', 'x-request-id', 'set-cookie')
            hdr = u"\n".join(u"%s: %s" % (k, ustr(v)[:200])
                             for k, v in response.headers.items() if k.lower() in interesting)
            raise UserError(
                _(u"Jurnal.ID (%s) membalas halaman HTML, bukan JSON.\n"
                  u"URL: %s\n"
                  u"Status HTTP: %s\n"
                  u"Judul halaman: %s\n\n"
                  u"Isi halaman:\n%s\n\n"
                  u"Header respon:\n%s\n\n"
                  u"Artinya request ditolak sebelum sampai ke API Jurnal "
                  u"(firewall/WAF, IP diblokir, maintenance, atau URL salah). Data belum diproses.")
                % (label, url, response.status_code, ustr(title),
                   self._jurnal_cut(text, 800) or u'-', hdr or u'-'))

        if response.status_code in accept_status:
            if not isinstance(result, dict):
                result = {}
            result['_http_status'] = response.status_code
            return result

        if response.status_code not in (200, 201):
            hint = u''
            if response.status_code in (401, 403):
                hint = _(u"\n\nCek: Client ID/Secret benar, credential sudah diberi akses ke "
                         u"Jurnal API di developers.mekari.com, base_url sesuai (production vs "
                         u"sandbox), dan jam server Odoo akurat (selisih maks 5 menit / pakai NTP).")
            elif response.status_code == 404:
                hint = _(u"\n\nEndpoint tidak ditemukan. Cek URL API.")
            elif response.status_code == 422:
                hint = _(u"\n\nData ditolak validasi Jurnal (cek nama customer, produk, "
                         u"pajak, tanggal, dll).")
            raise UserError(
                _(u"Gagal kirim ke Jurnal.ID (%s)\n"
                  u"Status HTTP: %s%s\n\n"
                  u"Pesan error:\n%s\n\n"
                  u"Respon mentah:\n%s\n\n"
                  u"Data yang dikirim:\n%s") % (
                    label,
                    response.status_code,
                    hint,
                    self._jurnal_extract_errors(result) or u'-',
                    self._jurnal_cut(response.text),
                    self._jurnal_cut(body),
                ))
        return result

    # ------------------------------------------------------------------
    # Tombol
    # ------------------------------------------------------------------
    @api.multi
    def push_invoice_jurnal(self):
        for picking in self:
            picking._push_invoice_jurnal_one()
        return True

    def _push_invoice_jurnal_one(self):
        self.ensure_one()

        if self.x_status_invoice == 'created':
            raise UserError(_(u"Invoice untuk %s sudah pernah dibuat di Jurnal.ID.") % self.name)

        self.env.cr.execute("""
            select sp.name sjk, sp.min_date tgl_kirim, sls.so, sls.customer, sls.alamat, sls.email,
                   sls.product, sm.product_uom_qty, sls.price_unit, sls.tax, sp.state, sls.cus_jurnal,
                   sls.phone, sls.mobile, sls.npwp, sls.cus_id, sls.sales, COALESCE(sls.po_cust, '') po_cust
            from stock_picking sp
            left join stock_move sm on sp.id = sm.picking_id
            left join (
                select so.id soid, so.name so, so.procurement_group_id group_id, rp.id cus_id,
                       rp.name customer, rp.x_name_jurnal cus_jurnal, rp.street alamat, rp.email,
                       rp.phone, rp.mobile, rp.x_npwp npwp,
                       sol.product_id, pt.name product,
                       sol.price_unit, act.id idtax, act.name tax, rps.name sales, so.x_po_cust po_cust
                from sale_order so
                left join res_partner rp on so.partner_id = rp.id
                left join sale_order_line sol on so.id = sol.order_id
                left join product_product pp on sol.product_id = pp.id
                left join product_template pt on pp.product_tmpl_id = pt.id
                left join account_tax_sale_order_line_rel tx on sol.id = tx.sale_order_line_id
                left join account_tax act on tx.account_tax_id = act.id
                left join res_users ru on so.user_id = ru.id
                left join res_partner rps on ru.partner_id = rps.id
                where so.state in ('done', 'sale')
            ) sls on sm.group_id = sls.group_id and sm.product_id = sls.product_id
            where sp.picking_type_id = 4
              and sm.picking_id = %s
            order by sp.min_date, sp.id desc
        """, (self.id,))
        rows = self.env.cr.fetchall()

        # ---------- Validasi data sebelum kirim ----------
        if not rows:
            raise UserError(_(u"Tidak ada data untuk dikirim dari %s.\n\n"
                              u"Cek: picking type harus = 4 (Delivery) dan picking punya stock move.")
                            % self.name)

        tanpa_so = [r for r in rows if not r[2]]
        if tanpa_so:
            raise UserError(_(u"%s baris tidak terhubung ke Sales Order (SO belum confirm/done, "
                              u"atau produk di SJ tidak ada di baris SO).\n"
                              u"Invoice tidak dikirim.") % len(tanpa_so))

        tanpa_harga = [ustr(r[6]) for r in rows if r[8] is None]
        if tanpa_harga:
            raise UserError(_(u"Harga kosong untuk produk:\n%s") % u"\n".join(tanpa_harga))

        first = rows[0]
        if not first[1]:
            raise UserError(_(u"Tanggal kirim (min_date) %s kosong.") % self.name)

        x_tgl_kirim = datetime.strptime(first[1], '%Y-%m-%d %H:%M:%S').strftime('%Y-%m-%d')
        x_no_SJK = first[0]
        x_no_so = first[2]
        x_address = first[4] or ''
        x_po_cust = ustr(first[17] or '').strip()
        x_memo = u"%s , %s" % (ustr(first[2]), ustr(first[0]))
        if x_po_cust:
            x_memo += u" , %s" % x_po_cust
        x_sales = first[16]
        x_cusjurnalid = first[11]

        # ---------- Buat customer di Jurnal jika belum ada ----------
        if not x_cusjurnalid:
            customer_payload = {
                "customer": {
                    "associate_company": first[3],
                    "display_name": first[3],
                    "address": first[4],
                    "tax_no": None,
                    "mobile": first[13],
                    "phone": first[12],
                    "disable_max_credit_limit": True,
                    "custom_id": first[15],
                    "default_ar_account": {
                        "id": 34106265,
                        "name": "Piutang Usaha (Account Receivable)"
                    },
                    "default_ap_account": {
                        "id": 34106264,
                        "name": "Hutang Usaha Lokal (Account Payable)"
                    }
                }
            }
            res = self._jurnal_post('customers', customer_payload, 'Buat Customer',
                                    accept_status=(409,))

            x_cusjurnalid = first[3]
            self.env['res.partner'].browse(first[15]).write({'x_name_jurnal': x_cusjurnalid})
            # commit agar customer tidak dibuat dobel di Jurnal jika invoice di bawah gagal
            self.env.cr.commit()
            if res.get('_http_status') == 409:
                # Nama kontak sudah ada di Jurnal -> pakai kontak yang sudah ada
                self.message_post(body=_(u"Customer <b>%s</b> sudah ada di Jurnal.ID "
                                         u"(ID Jurnal: %s), memakai kontak yang ada.")
                                  % (x_cusjurnalid, res.get('id', '-')))
            else:
                self.message_post(body=_(u"Customer <b>%s</b> berhasil dibuat di Jurnal.ID.")
                                  % x_cusjurnalid)

        # ---------- Baris invoice ----------
        dt_product = []
        for r in rows:
            dt_product.append({
                "quantity": r[7],
                "rate": r[8],
                "discount": 0,
                "product_name": "STICKER",
                "description": r[6],
                "line_tax_id": 583130,
                "line_tax_name": "PPN",
            })

        invoice_payload = {
            "sales_invoice": {
                "transaction_date": x_tgl_kirim,
                "transaction_lines_attributes": dt_product,
                "shipping_date": x_tgl_kirim,
                "shipping_price": 0,
                "shipping_address": x_address,
                "reference_no": x_no_so,
                "tracking_no": x_no_SJK,
                "address": x_address,
                "due_date": x_tgl_kirim,
                "person_name": x_cusjurnalid,
                "tags": [x_sales] if x_sales else [],
                "source": "ERP",
                "use_tax_inclusive": False,
                "memo": x_memo,
                "tax_after_discount": True,
            }
        }

        result = self._jurnal_post('sales_invoices', invoice_payload, 'Buat Sales Invoice')

        inv = result.get('sales_invoice', {}) if isinstance(result, dict) else {}
        self.x_status_invoice = 'created'
        self.message_post(body=_(u"Sales Invoice berhasil dibuat di Jurnal.ID.<br/>"
                                 u"No. Invoice: <b>%s</b><br/>ID Jurnal: %s<br/>Customer: %s")
                          % (inv.get('transaction_no', '-'), inv.get('id', '-'), x_cusjurnalid))
        return True


class stock_line(models.Model):
    _inherit = 'stock.pack.operation'

    x_weight = fields.Float(string='Total Weight (Kg)')
    x_qty_total = fields.Float(string='Qty Total (Roll/Sheet)')
    x_note = fields.Char(string='Description')
    x_picking_type_id = fields.Integer(string='Picking Type')