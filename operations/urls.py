from django.urls import path
from . import views
 
app_name = 'operations'
 
urlpatterns = [
    # ── Scanner unificado ─────────────────────────────────────────────────────
    path('scanner/', views.ScannerView.as_view(), name='scanner'),

    # ── Mis intervenciones ───────────────────────────────────────────────────
    path('mis-intervenciones/', views.MisIntervencionesView.as_view(), name='mis_intervenciones'),
 
    # ── Fotos de la intervención ─────────────────────────────────────────────
    path('fotos/<str:tipo>/<int:registro_id>/', views.SubirFotoView.as_view(),   name='subir_foto'),
    path('fotos/<int:foto_id>/',                views.FotoView.as_view(),        name='foto'),
    path('fotos/<int:foto_id>/eliminar/',       views.EliminarFotoView.as_view(),name='eliminar_foto'),

    # ── Rack — flujo completo ─────────────────────────────────────────────────
    path('rack/<int:rack_id>/',              views.FichaTecnicaView.as_view(),   name='ficha'),
    path('rack/<int:rack_id>/iniciar/',      views.IniciarActividadView.as_view(),name='iniciar'),
    path('registro/<int:registro_id>/checkin/',        views.CheckInView.as_view(),      name='checkin'),
    path('registro/<int:registro_id>/checkin/saltar/', views.SaltarCheckInView.as_view(),name='saltar_checkin'),
    path('registro/<int:registro_id>/checkout/',       views.CheckOutView.as_view(),     name='checkout'),
    path('registro/<int:registro_id>/pdf/',            views.IntervencionPDFView.as_view(), name='pdf_rack'),
 
    # ── Rack — API QR ─────────────────────────────────────────────────────────
    path('api/rack/<path:id_qr>/', views.api_rack_qr, name='api_rack_qr'),
 
    # ── Planta Eléctrica — flujo completo ────────────────────────────────────
    path('planta/<int:planta_id>/',          views.FichaPlantaView.as_view(),          name='ficha_planta'),
    path('planta/<int:planta_id>/iniciar/',  views.IniciarRevisionPlantaView.as_view(),name='iniciar_planta'),
    path('planta/revision/<int:registro_id>/', views.RevisionPlantaView.as_view(),     name='revision_planta'),
    path('planta/revision/<int:registro_id>/pdf/', views.PlantaPDFView.as_view(),      name='pdf_planta'),
 
    # ── Aires acondicionados — una visita por tienda ─────────────────────────
    path('aires/tienda/<int:tienda_id>/',          views.FichaAiresView.as_view(),         name='ficha_aires'),
    path('aires/tienda/<int:tienda_id>/iniciar/',  views.IniciarVisitaAiresView.as_view(), name='iniciar_aires'),
    path('aires/visita/<int:registro_id>/',        views.VisitaAiresView.as_view(),        name='visita_aires'),
    path('aires/visita/<int:registro_id>/pdf/',    views.AiresPDFView.as_view(),           name='pdf_aires'),

    # ── Planta Eléctrica — API QR ────────────────────────────────────────────
    path('api/planta/<path:id_qr>/', views.api_planta_qr, name='api_planta_qr'),
]