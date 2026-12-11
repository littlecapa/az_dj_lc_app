from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.static import serve
from django.http import HttpResponse

from leisure.mcp_server import LeisureMcpView

urlpatterns = [
    path('', include('homepage.urls')),
    path('chess/', include('chess.urls')),
    path('rezepte/', include('recipes.urls')),
    path('fintech/', include('fintech.urls')),
    path('demo/fintech/', include(('fintech.urls_demo', 'fintech'), namespace='fintech_demo')),
    path('health/', include('health.urls')),
    path('travel/', include('travel.urls')),
    path('bordkasse/', include('bordkasse.urls')),
    path('leisure/', include('leisure.urls')),
    path('events/mcp', LeisureMcpView.as_view()),  # alte MCP-URL, Übergang bis Cowork auf /leisure/mcp umgestellt ist
    path('tasks/', include('tasks.urls')),
    path('cowork/', include('cowork.urls')),
    path('turnieranmeldung/', include('turnieranmeldung.urls')),
    path('telegram/', include('telegram_app.urls')),
    path('', include('core.urls')),
    path('admin/', admin.site.urls),
    path('robots.txt', 
         lambda request: HttpResponse(
             "User-agent: *\nAllow: /\n\n"
             "Sitemap: https://littlecapa.com/sitemap.xml", 
             content_type='text/plain'
         ), 
         name='robots_txt'
    ),
    path('sitemap.xml', 
         lambda request: HttpResponse(
             '''<?xml version="1.0"?>
             <urlset><url><loc>https://littlecapa.com/</loc></url></urlset>''',
             content_type='application/xml'
         )),
    path(r'\.php$', 
        lambda request: HttpResponse(status=410)  # "Gone forever"
    ),
    path(r'\.(env|bak|config|git)$', lambda request: HttpResponse(status=410)),
]

# Standard-Weg für Development (DEBUG=True)
if settings.DEBUG:
    from django.conf.urls.static import static
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# TRICK für Production (DEBUG=False)
else:
    # Wir sagen Django explizit: "Ja, du darfst diese Dateien servieren, 
    # auch wenn du glaubst, du solltest es nicht tun."
    urlpatterns += [
        re_path(r'^media/(?P<path>.*)$', serve, {
            'document_root': settings.MEDIA_ROOT,
        }),
        re_path(r'^static/(?P<path>.*)$', serve, {
            'document_root': settings.STATIC_ROOT,
        }),
    ]