"""Optional offscreen GLSL colour renderer.

An offscreen surface is made on the GUI thread; a worker owns its context,
program and a single input texture/FBO. No change to multimedia playback or
scene composition is required. Unsupported drivers fall back to CPU.
"""
import os
import struct

VERTEX = """
attribute vec2 position;
varying vec2 uv;
void main() {
    gl_Position = vec4(position, 0.0, 1.0);
    uv = vec2(position.x * 0.5 + 0.5, 0.5 - position.y * 0.5);
}
"""
FRAGMENT = """
#ifdef GL_ES
precision highp float;
#endif
uniform sampler2D source;
uniform vec2 pixel;
uniform vec3 offset_rgb;
uniform vec4 gains; // exposure, contrast, saturation, sharpen
uniform vec4 tones; // highlights, brilliance, fade, vignette
varying vec2 uv;
float luminance(vec3 c) { return dot(c, vec3(0.2126, 0.7152, 0.0722)); }
vec3 grade(vec2 at) {
    vec3 c = texture2D(source, at).rgb + offset_rgb;
    c = clamp((c * gains.x - 0.5) * gains.y + 0.5, 0.0, 1.0);
    float l = luminance(c);
    c += vec3(l*l*tones.x*0.48);
    l = 1.0 - luminance(c);
    c += vec3(l*l*tones.y*0.36);
    c = mix(vec3(luminance(c)), c, gains.z);
    return clamp(c, 0.0, 1.0);
}
void main() {
    vec3 c = grade(uv);
    if (gains.w > 0.0) {
        vec3 detail = c*4.0 - grade(uv+vec2(pixel.x,0.0))
            -grade(uv-vec2(pixel.x,0.0))-grade(uv+vec2(0.0,pixel.y))
            -grade(uv-vec2(0.0,pixel.y));
        c += detail*gains.w*2.75/8.0;
    }
    c = c*(1.0-tones.z*0.55)+tones.z*0.30;
    // Match CPU linspace(-1,1), including pixel-centre offsets.
    vec2 p = (uv-vec2(0.5))*2.0 / max(vec2(0.000001),vec2(1.0)-pixel);
    if (pixel.x >= 1.0) p.x = -1.0;
    if (pixel.y >= 1.0) p.y = -1.0;
    float v = clamp((dot(p,p)-0.10)/1.40,0.0,1.0);
    c *= 1.0-tones.w*0.88*v;
    float a = texture2D(source, uv).a;
    gl_FragColor = vec4(clamp(c,0.0,1.0)*a, a);
}
"""

def create_surface():
    """Must be called on the GUI thread. None means use the CPU."""
    if os.environ.get("VIDEOEDITOR_GPU_PREVIEW", "1") == "0":
        return None
    try:
        from PySide6.QtGui import QOffscreenSurface, QSurfaceFormat, QGuiApplication, QOpenGLContext
        app = QGuiApplication.instance()
        if app is None or app.platformName() in ("offscreen", "minimal"):
            return None
        if not QOpenGLContext.supportsThreadedOpenGL():
            return None
        fmt = QSurfaceFormat()
        fmt.setRenderableType(QSurfaceFormat.RenderableType.OpenGL)
        fmt.setVersion(2, 1)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.NoProfile)
        surface = QOffscreenSurface()
        surface.setParent(app)  # GUI-thread lifetime; worker posts deleteLater
        surface.setFormat(fmt)
        surface.create()
        if surface.isValid():
            return surface
        surface.deleteLater()
    except Exception:
        pass
    return None

def shader_parameters(settings, w, h):
    def g(k, lo=-100., hi=100.):
        return max(lo, min(hi, float(settings.get(k, 0))))/100.
    temp,tint,exp,con,sat = (g(k) for k in ("temperature","tint","exposure","contrast","saturation"))
    offset = (temp*.20+tint*.09, -tint*.18, -temp*.20+tint*.09)
    gain = (2.**(exp*1.65), 1.+1.65*con if con>=0 else .06+.94*(1.+con)**1.45,
            (1.+sat)**2 if sat<0 else 1.+1.85*sat, g("sharpen",0.,150.))
    tone = (g("highlights"),g("brilliance"),g("fade",0.),g("vignette"))
    return (1./w,1./h), offset, gain, tone

class GPUColour:
    def __init__(self, surface):
        self.surface = surface
        self.context = self.program = self.buffer = self.texture = self.fbo = None
        self.key = None
        self.failed = False

    @staticmethod
    def supports(image, settings):
        # Keep broad clarity and random particles on the exact CPU path.
        # Blur (if requested) is applied separately by the shared CPU blur.
        supported = {"temperature","tint","exposure","contrast","highlights","brilliance",
                     "saturation","sharpen","fade","vignette","blur"}
        return not any(v for k,v in settings.items() if k not in supported)

    def _open(self):
        from PySide6.QtGui import QOpenGLContext
        from PySide6.QtOpenGL import QOpenGLShaderProgram, QOpenGLShader, QOpenGLBuffer
        self.context = QOpenGLContext()
        self.context.setFormat(self.surface.format())
        if not self.context.create() or not self.context.makeCurrent(self.surface):
            raise RuntimeError("OpenGL context unavailable")
        self.gl = self.context.functions()
        self.gl.initializeOpenGLFunctions()
        try:
            renderer = self.gl.glGetString(0x1F01)
            renderer = str(renderer).lower()
            if any(x in renderer for x in ("llvmpipe","softpipe","gdi generic","swiftshader","software rasterizer")):
                raise RuntimeError("Software OpenGL renderer")
        except (AttributeError, TypeError):
            pass
        self.program = QOpenGLShaderProgram()
        if not self.program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, VERTEX):
            raise RuntimeError(self.program.log())
        if not self.program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, FRAGMENT):
            raise RuntimeError(self.program.log())
        if not self.program.link():
            raise RuntimeError(self.program.log())
        self.buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
        if not self.buffer.create() or not self.buffer.bind():
            raise RuntimeError("GPU vertex buffer unavailable")
        data = struct.pack("8f", -1,-1, 1,-1, -1,1, 1,1)
        self.buffer.allocate(data, len(data))
        self.buffer.release()
        # Probe a tiny asymmetric image on first use will happen below.
        self.context.doneCurrent()

    def render(self, image, settings, key):
        """Return a new image, or None to request CPU fallback."""
        if self.failed or not self.supports(image,settings):
            return None
        try:
            from PySide6.QtGui import QVector2D, QVector3D, QVector4D, QImage
            from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLTexture
            if self.context is None:
                self._open()
            if not self.context.makeCurrent(self.surface):
                raise RuntimeError("Cannot activate GPU context")
            w,h = image.width(),image.height()
            if self.fbo is None or (self.fbo.size().width(),self.fbo.size().height()) != (w,h):
                self.fbo = QOpenGLFramebufferObject(w,h)
                if not self.fbo.isValid():
                    raise RuntimeError("GPU framebuffer unavailable")
            if self.texture is None or self.key != key:
                if self.texture is not None:
                    self.texture.destroy()
                self.texture = QOpenGLTexture(image.convertToFormat(QImage.Format.Format_RGBA8888),
                    QOpenGLTexture.MipMapGeneration.DontGenerateMipMaps)
                self.texture.setMinMagFilters(QOpenGLTexture.Filter.Nearest,QOpenGLTexture.Filter.Nearest)
                self.texture.setWrapMode(QOpenGLTexture.WrapMode.ClampToEdge)
                self.key = key
                if not self.texture.isCreated():
                    raise RuntimeError("GPU texture unavailable")
            if not self.fbo.bind() or not self.program.bind() or not self.buffer.bind():
                raise RuntimeError("GPU rendering bind failed")
            self.gl.glViewport(0,0,w,h)
            self.gl.glDisable(0x0BE2) # GL_BLEND
            self.gl.glDisable(0x0B71) # GL_DEPTH_TEST
            self.texture.bind(0)
            self.program.setUniformValue("source", 0)
            px,offset,gain,tone = shader_parameters(settings,w,h)
            self.program.setUniformValue("pixel", QVector2D(*px))
            self.program.setUniformValue("offset_rgb", QVector3D(*offset))
            self.program.setUniformValue("gains", QVector4D(*gain))
            self.program.setUniformValue("tones", QVector4D(*tone))
            loc=self.program.attributeLocation("position")
            self.program.enableAttributeArray(loc)
            self.program.setAttributeBuffer(loc,0x1406,0,2,0)
            self.gl.glDrawArrays(0x0005,0,4) # GL_TRIANGLE_STRIP
            self.program.disableAttributeArray(loc)
            self.buffer.release()
            self.texture.release()
            self.program.release()
            result = self.fbo.toImage(True)
            self.fbo.release()
            if self.gl.glGetError() or result.isNull():
                raise RuntimeError("OpenGL colour rendering failed")
            self.context.doneCurrent()
            return result
        except Exception as exc:
            print("GPU preview unavailable; using CPU:", exc, flush=True)
            self.failed=True
            self.close()
            return None

    def close(self):
        # Called only by the worker thread which owns the context.
        try:
            if self.context is not None and self.context.makeCurrent(self.surface):
                if self.texture is not None: self.texture.destroy()
                if self.buffer is not None: self.buffer.destroy()
                self.texture = self.buffer = self.program = self.fbo = None
                self.context.doneCurrent()
        except Exception:
            pass
        self.texture=self.buffer=self.program=self.fbo=None
        self.context=None
        self.gl=None

def matches_reference(image, reference):
    """Check sample colour/alpha, including orientation, on a new driver."""
    import numpy as np
    from PySide6.QtGui import QImage
    if image.size()!=reference.size():return False
    def samples(im):
        im=im.convertToFormat(QImage.Format.Format_RGBA8888)
        return np.array([im.pixelColor(x,y).getRgb()
            for y in range(0,im.height(),max(1,im.height()//12))
            for x in range(0,im.width(),max(1,im.width()//12))], dtype=np.int16)
    a,b=samples(image),samples(reference)
    opaque=b[:,3]>=240
    return (not opaque.any() or np.max(np.abs(a[opaque]-b[opaque]))<=3) and np.max(np.abs(a[:,3]-b[:,3]))<=2
