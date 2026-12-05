import type { OrbContact, OrbFrame } from "./orbMotion";

const untouched: OrbContact = { x: 0, y: 0, hover: 0, press: 0 };

const vertex = `
attribute vec2 position;
varying mediump vec2 screen;
void main() {
  screen = position;
  gl_Position = vec4(position, 0., 1.);
}
`;

const fragment = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
varying mediump vec2 screen;
uniform vec4 sound;    // level, bass, midrange, treble
uniform vec4 activity; // speaking, listening, thinking, onset
uniform vec4 motion;   // time, crest travel, breath, pixel size
uniform vec4 contact;  // pointer xy, hover, press

// Kiro dawn, in the sRGB coordinates of the premultiplied canvas.
const vec3 apricot=vec3(1.,.788,.627);
const vec3 rose=vec3(.953,.608,.671);
const vec3 lilac=vec3(.678,.612,.949);
const vec3 dusk=vec3(.455,.384,.839);
const vec3 cream=vec3(1.,.969,.937);

float gauss(float x,float width) {
  float v=x/width;
  return exp(-v*v);
}
vec4 light(vec3 color,float amount) {
  float opacity=clamp(amount,0.,1.);
  return vec4(color*opacity,opacity);
}
vec4 over(vec4 front,vec4 back) { return front+back*(1.-front.a); }

vec4 addRay(vec4 body,vec2 uv,vec2 source,float swell,float px) {
  float x=uv.x, t=motion.x;
  float onset=activity.w*activity.x, air=sound.w*activity.x;
  // Both sheets share a focus above the bowl. The voice opens the distance
  // between them; the brighter edges keep traveling through the crossing.
  float rayOpen=smoothstep(.012,.80,swell);
  float rayLength=.66+.30*rayOpen;
  float rayX=x-.27*source.x;
  float rayU=rayX/rayLength;
  float rayTaper=1.-smoothstep(.70,1.025,abs(rayU));
  float rayBelly=max(0.,1.-rayU*rayU);
  float rayCrest=onset*(2.*motion.y-1.);
  float rayFocus=.23*source.x+rayLength*(.055+.22*rayOpen)*sin(1.22*t+.58*sin(.62*t))+.068*rayCrest;
  float rayDx=(rayX-rayFocus)/rayLength;
  float rayTwist=sin(3.12*rayDx+.07*sin(1.45*t)*rayDx)*(.024+.194*rayOpen)*rayBelly;
  float rayAxis=source.y+rayX*(.083+.037*sin(.7*t))+.027*rayOpen*rayBelly*sin(3.3*rayX-.82*t);
  float rayY=uv.y-rayAxis;
  float rayWidth=.010+(.024+.107*rayOpen+.016*onset)*rayBelly;
  float warmFace=(rayY-rayTwist)/rayWidth;
  float coolFace=(rayY+.80*rayTwist)/(.82*rayWidth);
  float warmShare=.27+.73*(1.-smoothstep(-.56,.58,rayDx));
  float coolShare=.29+.71*smoothstep(-.55,.47,rayDx);
  float warmBeam=warmShare*exp(-pow(abs(warmFace)*mix(.82,1.18,smoothstep(-.30,.30,warmFace)),2.7));
  float coolBeam=coolShare*exp(-pow(abs(coolFace)*mix(1.20,.81,smoothstep(-.30,.30,coolFace)),2.65));
  float total=warmBeam+coolBeam;
  float focus=gauss(rayDx,.49);
  vec3 peach=mix(apricot,rose,.17+.54*smoothstep(-.76,.52,rayDx));
  vec3 violet=mix(dusk,lilac,.64+.31*smoothstep(-.24,.95,rayDx));
  vec3 rayColor=(peach*warmBeam+violet*coolBeam)/max(.001,total);
  float overlap=min(warmBeam,coolBeam)*focus;
  rayColor=mix(rayColor,cream,clamp(1.55*overlap+.11*total,0.,.96));

  // Scatter the warm and cool light around their own curved sheets.
  // The longer, low-opacity falloff leaves the warm-white crossing in focus.
  float warmGlow=gauss(warmFace,3.08)*warmShare;
  float coolGlow=gauss(coolFace,3.26)*coolShare;
  float scatter=gauss(rayY,.098+.184*rayOpen)*gauss(rayDx,.78);
  float haloTaper=1.-smoothstep(.62,1.08,abs(rayU));
  vec3 scatterHue=mix(rose,lilac,smoothstep(-.55,.60,rayDx));
  body=over(light(scatterHue,haloTaper*scatter*(.26+.26*rayOpen)),body);
  body=over(light(mix(rose,apricot,.48),haloTaper*warmGlow*(.28+.16*rayOpen)),body);
  body=over(light(mix(lilac,cream,.19),haloTaper*coolGlow*(.25+.18*rayOpen)),body);
  body=over(light(rayColor,rayTaper*(1.-exp(-2.9*total))),body);
  float warmLip=gauss(warmFace-.29,.29)*(.25+.29*focus)*warmShare;
  float coolLip=gauss(coolFace+.29,.28)*(.23+.31*focus)*coolShare;
  body=over(light(mix(apricot,cream,.71),rayTaper*warmLip),body);
  body=over(light(mix(lilac,cream,.69),rayTaper*coolLip),body);
  float lineY=rayY-.11*rayTwist;
  float ridge=gauss(lineY,.007+px*.35+(.011+.024*rayOpen)*focus);
  float softFocus=gauss(lineY,.057+.110*rayOpen)*gauss(rayDx,.37);
  body=over(light(mix(apricot,cream,.84),rayTaper*softFocus*(.43+.23*rayOpen)),body);
  body=over(light(cream,rayTaper*focus*ridge*(.86+.14*rayOpen)),body);
  // A spectral streak travels along the near edge of each bend. A little
  // color survives in the bloom around the narrow, near-white glints.
  float warmGlint=gauss(warmFace-.62,.15+.40*px/rayWidth)*gauss(rayDx+.31,.30);
  float coolGlint=gauss(coolFace+.61,.14+.35*px/rayWidth)*gauss(rayDx-.34,.28);
  float glintStrength=rayTaper*(.25+.49*rayOpen+.09*air);
  body=over(light(mix(cream,apricot,.17),glintStrength*warmGlint),body);
  body=over(light(mix(cream,lilac,.19),glintStrength*coolGlint),body);
  float streak=gauss(lineY,.005+.44*px+.011*rayOpen)*gauss(rayDx,.67);
  body=over(light(mix(cream,vec3(1.),.48),rayTaper*streak*(.52+.36*rayOpen)),body);
  return body;
}

// A tinted glass chamber borrows the four stops of Kiro's dawn mark. The
// ray and its reflection move together with the outgoing voice envelope.
vec4 sunwell(vec2 p,float px) {
  float r=length(p), inside=1.-r;
  float cover=smoothstep(-px,px,inside);
  if(cover<=0.) return vec4(0.);

  float t=motion.x;
  float speaking=activity.x;
  float voice=sound.x*speaking, bass=sound.y*speaking, mid=sound.z*speaking;
  float air=sound.w*speaking, onset=activity.w*speaking;
  float swell=clamp(.72*voice+.19*bass+.12*mid+.14*onset,0.,1.);
  float z=sqrt(max(0.,1.-r*r));
  float fresnel=pow(1.-z,2.);
  vec2 uv=p*(1.-.094*z);
  float x=uv.x, span=max(0.,1.-x*x);
  float cool=smoothstep(-.49,.79,x+.12*uv.y);
  vec3 well=mix(mix(apricot,rose,.21),mix(lilac,dusk,.24),cool);

  // Light transmits through the middle. Its longer path at the edges
  // picks up the violet and rose of the glass.
  vec3 dome=mix(mix(rose,dusk,.56),mix(lilac,dusk,.60),cool);
  vec4 body=light(dome,.32+.28*fresnel);
  float roseWindow=gauss(p.x+.60,.43)*gauss(p.y-.17,.80);
  float lilacWindow=gauss(p.x-.56,.48)*gauss(p.y-.26,.67);
  body=over(light(mix(rose,apricot,.30),.34*roseWindow),body);
  body=over(light(lilac,.34*lilacWindow),body);

  // A long studio reflection bends at the glass shoulder, catching one
  // fine highlight on its inside edge.
  vec2 lamp=p-vec2(-.34,.58);
  vec2 box=vec2(dot(lamp,vec2(.89,.45)),dot(lamp,vec2(-.45,.89)));
  float arch=box.y+.40*box.x*box.x;
  float skylight=gauss(arch,.12)*gauss(box.x,.51);
  float lip=gauss(arch-.070,.019+px)*gauss(box.x+.10,.26);
  body=over(light(mix(lilac,cream,.56),.28*skylight+.21*lip),body);
  float reflectedWindow=gauss(inside-.10,.032)*gauss(p.y-.12,.52);
  body=over(light(mix(rose,lilac,smoothstep(-.3,.55,x)),.36*reflectedWindow),body);

  float surface=-.515+.28*x*x-.073*x+sin(5.2*x-.94*t)*(.012+.038*swell)*span;
  float y=uv.y-surface;
  float pool=1.-smoothstep(-.034,.057,y);
  float basinLight=gauss(y+.23-.08*x,.17)*(.64+.36*gauss(x+.1,.73));
  float pinkCurrent=gauss(x+.02,.45)*gauss(y+.19,.30);
  vec3 liquid=mix(well,rose,.47*pinkCurrent);
  // A longer optical path between the two caustics deepens the logo pigments.
  liquid=mix(liquid*liquid,liquid,.57+.42*basinLight);
  body=over(light(liquid,pool*(.44+.37*basinLight)),body);
  float farLip=gauss(y-.043,.023)*(.24+.64*smoothstep(.07,.68,abs(x+.08)));
  body=over(light(mix(rose,lilac,cool),.63*farLip),body);
  float lowerLine=-.146+.17*x*x+.045*sin(3.4*x+.57*t)*span;
  float lowerLight=gauss(y-lowerLine,.024+.022*span)*(.18+.63*gauss(x-.20,.66));
  body=over(light(mix(well,cream,.45),.67*lowerLight),body);

  // The soft column first emerges from the far surface. It tapers to
  // nothing behind the ray, so the light reads as suspended in depth.
  float lift=.225+.49*swell+.035*sin(.63*t);
  float sourceX=-.156+(.047+.053*swell)*sin(.78*t+2.3);
  float sourceY=-.495+lift;
  float along=clamp(y/lift,0.,1.);
  float bend=mix(.04*sin(.57*t),sourceX,along*along)+.045*sin(3.14159*along);
  float rise=smoothstep(-.12,.085,y)*(1.-smoothstep(.57,1.04,y/lift));
  float shaft=gauss(x-bend,.095+.095*(1.-along)*(1.-along)+.019*bass)*rise;
  float vein=gauss(x-bend+.021,.034+.025*(1.-along))*rise;
  body=over(light(mix(rose,apricot,.58),shaft*.59),body);
  body=over(light(mix(apricot,cream,.52),vein*(.32+.18*voice)),body);

  // Two folds pull up from the pool. Each carries a different portion
  // of the dawn spectrum, with a long transparent interval between them.
  float arc=exp(-pow(abs((x-.51*sourceX)/(.35+.04*swell)),1.42));
  float drape=y-(.30+.57*swell)*.72*arc-.084*(x+.067)*arc;
  float spread=.36*gauss(x+.25,.34)+.52*gauss(x-.22,.40);
  float fold=gauss(drape,.043+.025*span)*spread;
  float thread=gauss(drape+.027,.009+px*.60)*spread;
  vec3 silk=mix(mix(rose,apricot,.49),lilac,smoothstep(-.10,.55,x));
  body=over(light(silk,fold),body);
  body=over(light(mix(silk,cream,.55),.78*thread),body);

  body=addRay(body,uv,vec2(sourceX,sourceY),swell,px);
  float landing=gauss(x-bend+.023,.23+.08*swell)*gauss(y+.087,.093);
  body=over(light(mix(apricot,cream,.36),landing*(.42+.14*voice)),body);

  // The convex floor makes a second, inverted image of the crossing. The
  // reflected caustic flattens as the emitting point gets farther away.
  vec2 reflected=vec2((x-.62*sourceX)/(.086+.11*swell),(y+.22+.12*swell)/(.055-.018*swell));
  float returned=exp(-dot(reflected,reflected))*pool;
  body=over(light(mix(apricot,cream,.59),returned*(.32+.30*voice)),body);

  float bottom=smoothstep(.35,.86,-p.y);
  float foot=gauss(inside-.055,.039)*bottom;
  float footFocus=.30+.54*gauss(p.x+.30,.52)+.32*gauss(p.x-.55,.27);
  body=over(light(mix(well,cream,.25),foot*footFocus),body);
  float cut=gauss(inside-.039,.007+px*.4)*gauss(p.x+.25,.34)*bottom;
  body=over(light(mix(apricot,cream,.72),cut*(.34+.19*air)),body);
  float returnArc=gauss(inside-.145,.047)*bottom;
  body=over(light(mix(rose,lilac,smoothstep(-.35,.58,p.x)),returnArc*.46),body);
  vec2 normal=p/max(.001,r);
  float key=gauss(normal.x+.44,.34)*smoothstep(.55,.92,normal.y);
  float flank=gauss(normal.y-.05,.46)*smoothstep(.48,.96,-normal.x);
  float footArc=(.27+.68*gauss(normal.x-.08,.62))*smoothstep(.40,.94,-normal.y);
  vec3 rim=mix(mix(rose,lilac,.64),well,bottom);
  body=over(light(mix(rim,cream,.25),gauss(inside-.009,.009+px*.7)*(.25+.59*key+.49*flank+.66*footArc)),body);
  body=over(light(mix(lilac,cream,.58),gauss(inside-.05,.014+px*.40)*key*.43),body);
  return body*cover;
}

void main() {
  const float radius=.82;
  vec2 hit=contact.xy/radius;
  hit*=min(1.,.97/max(.001,length(hit)));
  vec2 point=screen/radius;
  vec2 delta=point-hit;
  float reach=exp(-5.9*dot(delta,delta))*contact.z;
  vec2 p=point+delta*reach*(.27+.51*contact.w)+hit*reach*(.012+.043*contact.w);
  vec4 body=sunwell(p,motion.w/radius);
  vec2 tangent=normalize(vec2(.92,-.36)+hit*.14);
  vec2 up=vec2(-tangent.y,tangent.x);
  float u=dot(delta,tangent),v=dot(delta,up);
  float line=.085-2.6*u*u;
  float handGlint=gauss(v-line,.013+.005*contact.w)*gauss(u,.13);
  body=over(light(mix(lilac,cream,.72),reach*(.46+.39*contact.w)*handGlint*smoothstep(.0,.10,1.-length(p))),body);
  gl_FragColor=body;
}
`;

function compile(gl: WebGLRenderingContext, type: number, code: string) {
  const shader = gl.createShader(type);
  if (!shader) return null;
  gl.shaderSource(shader, code);
  gl.compileShader(shader);
  if (gl.getShaderParameter(shader, gl.COMPILE_STATUS)) return shader;
  gl.deleteShader(shader);
  return null;
}

export function createOrbGlass(canvas: HTMLCanvasElement) {
  const gl = canvas.getContext("webgl", {
    alpha: true, premultipliedAlpha: true, antialias: false, depth: false,
    stencil: false, preserveDrawingBuffer: false, powerPreference: "low-power",
  });
  if (!gl) return null;
  const program = gl.createProgram();
  const triangle = gl.createBuffer();
  const vs = compile(gl, gl.VERTEX_SHADER, vertex);
  const fs = compile(gl, gl.FRAGMENT_SHADER, fragment);
  if (program && vs && fs) {
    gl.attachShader(program, vs);
    gl.attachShader(program, fs);
    gl.linkProgram(program);
  }
  gl.deleteShader(vs);
  gl.deleteShader(fs);
  if (!triangle || !program || !vs || !fs || !gl.getProgramParameter(program, gl.LINK_STATUS)) {
    gl.deleteProgram(program);
    gl.deleteBuffer(triangle);
    return null;
  }
  gl.useProgram(program);
  const position = gl.getAttribLocation(program, "position");
  gl.bindBuffer(gl.ARRAY_BUFFER, triangle);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1,3,-1,-1,3]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(position);
  gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0);
  const sound = gl.getUniformLocation(program, "sound");
  const activity = gl.getUniformLocation(program, "activity");
  const motion = gl.getUniformLocation(program, "motion");
  const contact = gl.getUniformLocation(program, "contact");
  return {
    draw(frame: OrbFrame, pointer: OrbContact = untouched) {
      const width = gl.drawingBufferWidth, height = gl.drawingBufferHeight;
      if (width === 0 || height === 0) return;
      gl.viewport(0, 0, width, height);
      gl.uniform4f(sound, frame.level, frame.low, frame.mid, frame.high);
      gl.uniform4f(activity, frame.speaking, frame.listening, frame.thinking, frame.onset);
      gl.uniform4f(motion, frame.time, frame.travel, frame.breath, 2 / Math.min(width,height));
      gl.uniform4f(contact, pointer.x, pointer.y, pointer.hover, pointer.press);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    },
    dispose() {
      gl.disableVertexAttribArray(position);
      gl.deleteBuffer(triangle);
      gl.deleteProgram(program);
    },
  };
}
