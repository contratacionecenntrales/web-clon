# assets/

Única carpeta desde la que el sistema sube imágenes locales a Meta (`image_path` en las creatividades del spec).
Cualquier ruta fuera de aquí se rechaza (así un spec no puede subir archivos arbitrarios del equipo).
Cambia la carpeta con `META_ADS_ASSETS_DIR`. Su contenido no se sube a git.

```json
{"key": "IMG_DOLOR", "image_path": "dolor_v1.jpg", ...}            // → /adimages → image_hash
{"key": "VID_DOLOR", "video_file_url": "https://cdn.tu-web.com/v.mp4", "image_path": "miniatura.jpg", ...}
```
Los vídeos se suben desde una URL pública https y se espera a que Meta los procese («ready») antes de crear la
creatividad. Subir assets no genera gasto.
