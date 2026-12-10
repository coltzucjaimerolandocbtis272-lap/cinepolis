from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from flask import render_template, request, session, jsonify, abort
from bson import ObjectId
from pymongo import ReturnDocument
from urllib.parse import urlsplit
import secrets


def registrar_smartpass(app, reservas, alimentos):
    def now(): return datetime.now(timezone.utc)
    def filtro_activo(tipo):
        return {'estado': 'Confirmada', 'estado_pase': {'$nin': ['UTILIZADO','CANCELADO','VENCIDO']}, 'pase_vence_en': {'$gt': now()}}
    def preparar(doc, col, tipo):
        if doc.get('estado') != 'Confirmada' or doc.get('pase_vence_en'): return doc
        try:
            if tipo == 'cine':
                limite = datetime.fromisoformat(doc['fecha']+'T'+doc['horario']).replace(tzinfo=ZoneInfo('America/Cancun')) + timedelta(minutes=30)
            else:
                limite = doc['fecha_compra']
                if limite.tzinfo is None: limite = limite.replace(tzinfo=timezone.utc)
                limite += timedelta(hours=24)
        except (KeyError, ValueError, TypeError): return doc
        col.update_one({'_id':doc['_id'], 'pase_vence_en':{'$exists':False}}, {'$set':{'pase_vence_en':limite}})
        return col.find_one({'_id':doc['_id']})
    def estado(doc):
        if doc.get('estado') == 'Cancelada': return 'CANCELADO'
        if doc.get('estado') == 'Vencida': return 'VENCIDO'
        if doc.get('estado') != 'Confirmada': return 'PENDIENTE'
        if doc.get('estado_pase') in ('UTILIZADO','CANCELADO','VENCIDO'): return doc['estado_pase']
        limite=doc.get('pase_vence_en')
        if not limite: return 'PENDIENTE'
        if limite.tzinfo is None: limite=limite.replace(tzinfo=timezone.utc)
        return 'VENCIDO' if limite <= now() else 'ACTIVO'
    @app.context_processor
    def helpers():
        return {'estado_smartpass': lambda doc,tipo: estado(preparar(doc, reservas if tipo=='cine' else alimentos,tipo))}
    @app.get('/escaner')
    def escaner():
        if not session.get('admin'): abort(403)
        session.setdefault('csrf_pase',secrets.token_hex(24))
        return render_template('escaner.html')
    @app.post('/api/validar-pase')
    def validar_pase():
        if not session.get('admin'): abort(403)
        data=request.get_json(silent=True) or {}
        if not session.get('csrf_pase') or data.get('csrf') != session['csrf_pase']: abort(403)
        valor=str(data.get('folio','')).strip()[:500]
        valor=urlsplit(valor).path.rstrip('/').split('/')[-1]
        col=reservas; tipo='cine'; doc=col.find_one({'reserva_id':valor})
        if not doc and ObjectId.is_valid(valor):
            col=alimentos; tipo='alimentos'; doc=col.find_one({'_id':ObjectId(valor)})
        if not doc: return jsonify(estado='NO ENCONTRADO'),404
        doc=preparar(doc,col,tipo); actual=estado(doc)
        if actual!='ACTIVO': return jsonify(estado=actual),409
        filtro=filtro_activo(tipo); filtro['_id']=doc['_id']
        actualizado=col.find_one_and_update(filtro,{'$set':{'estado_pase':'UTILIZADO','validado_en':now(),'validado_por':session.get('usuario')}},return_document=ReturnDocument.AFTER)
        if not actualizado: return jsonify(estado=estado(col.find_one({'_id':doc['_id']}))),409
        return jsonify(estado='ACEPTADO',tipo=tipo,folio=valor)
    @app.post('/cancelar-pase')
    def cancelar_pase():
        if not session.get('admin') or not session.get('csrf_pase') or request.form.get('csrf') != session['csrf_pase']: abort(403)
        tipo=request.form.get('tipo')
        if tipo not in ('cine','alimentos') or not ObjectId.is_valid(request.form.get('id','')): abort(400)
        col=reservas if tipo=='cine' else alimentos
        filtro=filtro_activo(tipo); filtro['_id']=ObjectId(request.form['id'])
        col.update_one(filtro,{'$set':{'estado_pase':'CANCELADO','cancelado_en':now(),'cancelado_por':session.get('usuario')}})
        from flask import redirect, url_for
        return redirect(url_for('tablero'))
    @app.get('/tablero')
    def tablero():
        if not session.get('admin'): abort(403)
        session.setdefault('csrf_pase',secrets.token_hex(24))
        activos=[]
        conteo={k:0 for k in ('ACTIVO','UTILIZADO','CANCELADO','VENCIDO','PENDIENTE')}; ultimas=[]
        for col,tipo in ((reservas,'cine'),(alimentos,'alimentos')):
            for doc in col.find({}):
                doc=preparar(doc,col,tipo); e=estado(doc); conteo[e]+=1
                if e=='ACTIVO': activos.append({'id':str(doc['_id']),'tipo':tipo,'folio':doc.get('reserva_id',str(doc['_id']))})
                if doc.get('validado_en'): ultimas.append({'folio':doc.get('reserva_id',str(doc['_id'])),'tipo':tipo,'fecha':doc['validado_en']})
        ultimas.sort(key=lambda d:d['fecha'],reverse=True)
        return render_template('tablero.html',conteo=conteo,ultimas=ultimas[:20],activos=activos)
