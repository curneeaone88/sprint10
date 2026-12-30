# -*- coding: utf-8 -*-
"""Halaman login operator: pilih nama, ketik PIN, langsung masuk ke papan
'Semua OK per Proses'. Tidak ada auto-logout; keluar lewat tombol
'Ganti Operator (Logout)' di menu Produksi (/operator/logout)."""
import cgi
import datetime
import logging
from string import Template

import werkzeug
from werkzeug.security import check_password_hash

import odoo
from odoo import http, api, fields, SUPERUSER_ID
from odoo.http import request

_logger = logging.getLogger(__name__)

MAX_FAIL = 5
LOCK_MINUTES = 5

PAGE = Template(u"""<!DOCTYPE html>
<html lang="id"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Login Operator</title>
<style>
 body{font-family:Arial,Helvetica,sans-serif;background:#f3f5f8;margin:0;color:#222}
 h1{font-size:28px;margin:18px 20px 6px}
 p.sub{margin:0 20px 14px;color:#667;font-size:16px}
 .grid{display:flex;flex-wrap:wrap;padding:0 12px}
 .name{flex:0 0 calc(25% - 16px);margin:8px;padding:26px 8px;text-align:center;font-size:24px;
  font-weight:700;background:#fff;border:3px solid #cfd6e0;border-radius:12px;cursor:pointer}
 .name.sel{border-color:#2f80ed;background:#e8f1ff}
 .pad{background:#fff;margin:14px 20px;padding:16px;border-radius:12px;display:none;max-width:520px}
 .pad.show{display:block}
 .who{font-size:22px;font-weight:700;margin-bottom:8px}
 .pin{font-size:40px;letter-spacing:12px;text-align:center;height:56px;border:2px solid #cfd6e0;
  border-radius:8px;margin-bottom:10px}
 .keys{display:flex;flex-wrap:wrap}
 .key{flex:0 0 calc(33.33% - 10px);margin:5px;padding:20px 0;font-size:28px;font-weight:700;
  background:#eef1f6;border:0;border-radius:10px}
 .go{background:#27ae60;color:#fff}
 .del{background:#f2c200}
 .err{margin:0 20px 10px;padding:12px;background:#fde8e8;color:#a40000;font-size:20px;border-radius:8px}
 .none{margin:20px;font-size:18px}
</style></head><body>
<h1>Login Operator</h1>
<p class="sub">Ketuk nama Anda, lalu masukkan PIN.</p>
$error
<div class="grid">$names</div>
$nonemsg
<form method="post" action="/operator/login" id="f" autocomplete="off">
 <input type="hidden" name="csrf_token" value="$csrf"/>
 <input type="hidden" name="user_id" id="uid" value="$sel"/>
 <input type="hidden" name="pin" id="pinv" value=""/>
 <div class="pad $padshow" id="pad">
  <div class="who" id="who">$selname</div>
  <div class="pin" id="dots"></div>
  <div class="keys">
   <button type="button" class="key" data-k="1">1</button>
   <button type="button" class="key" data-k="2">2</button>
   <button type="button" class="key" data-k="3">3</button>
   <button type="button" class="key" data-k="4">4</button>
   <button type="button" class="key" data-k="5">5</button>
   <button type="button" class="key" data-k="6">6</button>
   <button type="button" class="key" data-k="7">7</button>
   <button type="button" class="key" data-k="8">8</button>
   <button type="button" class="key" data-k="9">9</button>
   <button type="button" class="key del" data-k="del">Hapus</button>
   <button type="button" class="key" data-k="0">0</button>
   <button type="submit" class="key go">Masuk</button>
  </div>
 </div>
</form>
<script>
(function(){
 var pin='', uid=document.getElementById('uid'), pv=document.getElementById('pinv'),
     dots=document.getElementById('dots'), pad=document.getElementById('pad'),
     who=document.getElementById('who');
 function draw(){dots.textContent=new Array(pin.length+1).join('\\u25CF');pv.value=pin;}
 var names=document.querySelectorAll('.name');
 for(var i=0;i<names.length;i++){names[i].onclick=function(){
   for(var j=0;j<names.length;j++){names[j].className='name';}
   this.className='name sel'; uid.value=this.getAttribute('data-id');
   who.textContent=this.textContent; pad.className='pad show'; pin=''; draw();};
   if(names[i].getAttribute('data-id')===uid.value){names[i].className='name sel';}}
 var keys=document.querySelectorAll('.key');
 for(var k=0;k<keys.length;k++){keys[k].onclick=function(){
   var v=this.getAttribute('data-k'); if(!v){return;}
   if(v==='del'){pin=pin.slice(0,-1);} else if(pin.length<8){pin+=v;} draw();};}
 draw();
})();
</script></body></html>""")


def _db():
    return request.session.db or http.db_monodb()


def _eligible(env):
    """Record lpj.operator.login yang boleh login lewat PIN."""
    recs = env['lpj.operator.login'].search([('active', '=', True)])
    return recs.filtered(
        lambda r: r.user_id.active and
        not r.user_id.has_group('base.group_system') and
        not r.user_id.has_group('base.group_erp_manager')
    ).sorted(key=lambda r: (r.user_id.name or u'').lower())


def _render(env, error=None, sel=None):
    users = _eligible(env)
    names = u''.join(
        u'<div class="name" data-id="%d">%s</div>' % (
            r.user_id.id, cgi.escape(r.user_id.name or u''))
        for r in users)
    sel_rec = users.filtered(lambda r: r.user_id.id == sel)[:1]
    sel_user = sel_rec.user_id
    return PAGE.substitute(
        error=(u'<div class="err">%s</div>' % cgi.escape(error)) if error else u'',
        names=names,
        nonemsg=u'' if users else
        u'<div class="none">Belum ada operator yang didaftarkan. Hubungi Admin ERP.</div>',
        csrf=request.csrf_token(),
        sel=sel_user.id if sel_rec else u'',
        selname=cgi.escape(sel_user.name) if sel_rec else u'',
        padshow=u'show' if sel_rec else u'')


class OperatorLogin(http.Controller):

    @http.route('/operator/login', type='http', auth='none', methods=['GET'])
    def login_page(self, **kw):
        db = _db()
        if not db:
            return request.make_response('Database tidak ditemukan.')
        request.session.db = db
        with odoo.registry(db).cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            html = _render(env)
        return request.make_response(
            html, headers=[('Content-Type', 'text/html; charset=utf-8'),
                           ('Cache-Control', 'no-store')])

    @http.route('/operator/login', type='http', auth='none', methods=['POST'])
    def login_submit(self, user_id=None, pin=None, **kw):
        db = _db()
        if not db:
            return request.make_response('Database tidak ditemukan.')
        request.session.db = db
        try:
            uid_sel = int(user_id)
        except (TypeError, ValueError):
            uid_sel = 0
        pin = (pin or u'').strip()
        error = None
        login = None
        ok_uid = None
        with odoo.registry(db).cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            rec = _eligible(env).filtered(lambda r: r.user_id.id == uid_sel)[:1]
            now = fields.Datetime.now()
            if not rec or not rec.pin_hash:
                error = u'Nama atau PIN tidak valid.'
            elif rec.locked_until and rec.locked_until > now:
                left = (fields.Datetime.from_string(rec.locked_until)
                        - datetime.datetime.utcnow()).seconds // 60 + 1
                error = u'PIN terkunci. Coba lagi dalam %d menit atau minta Admin membuka kunci.' % left
            elif not check_password_hash(rec.pin_hash, pin):
                fails = (rec.fail_count or 0) + 1
                vals = {'fail_count': fails}
                if fails >= MAX_FAIL:
                    vals['fail_count'] = 0
                    vals['locked_until'] = fields.Datetime.to_string(
                        datetime.datetime.utcnow() + datetime.timedelta(minutes=LOCK_MINUTES))
                    error = u'PIN salah %d kali. Terkunci %d menit.' % (MAX_FAIL, LOCK_MINUTES)
                else:
                    error = u'PIN salah. Sisa percobaan: %d.' % (MAX_FAIL - fails)
                rec.write(vals)
            else:
                rec.write({'fail_count': 0, 'locked_until': False})
                login = rec.user_id.login
                ok_uid = rec.user_id.id
            if error:
                html = _render(env, error=error, sel=uid_sel)
                cr.commit()
                return request.make_response(
                    html, headers=[('Content-Type', 'text/html; charset=utf-8'),
                                   ('Cache-Control', 'no-store')])
            cr.commit()
            try:
                action_id = env.ref('lpj_production.action_machine_board').id
            except Exception:
                action_id = False
        try:
            self._start_session(db, ok_uid, login)
        except Exception:
            _logger.exception("operator login: gagal membuat sesi")
            raise
        target = '/web#action=%d' % action_id if action_id else '/web'
        return werkzeug.utils.redirect(target)

    def _start_session(self, db, uid, login):
        """Isi sesi seperti OpenERPSession.authenticate, tanpa cek password
        (PIN sudah diperiksa di atas). Bergantung pada internal Odoo 10:
        verifikasi di staging."""
        from odoo.service import security
        sess = request.session
        # uid & login harus terisi SEBELUM token dihitung: Odoo 10 membaca
        # user dari session.uid di compute_session_token.
        sess.db = db
        sess.uid = uid
        sess.login = login
        with odoo.registry(db).cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            sess.session_token = security.compute_session_token(sess, env)
        request.uid = uid
        try:
            sess.get_context()
        except Exception:
            # konteks akan terisi lagi pada request berikutnya
            _logger.debug("operator login: get_context gagal", exc_info=True)

    @http.route('/operator/logout', type='http', auth='none')
    def logout(self, **kw):
        request.session.logout(keep_db=True)
        return werkzeug.utils.redirect('/operator/login')
