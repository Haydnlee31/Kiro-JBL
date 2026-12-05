import type { OrbPose } from "./orbBody";
import type { OrbContact, OrbFrame } from "./orbMotion";

// Kiro's call orb as a 3D glass object, ray-marched in one WebGL1 fragment shader (no 3D library).
//
// The glass sphere refracts with slight colour dispersion and reflects studio lights. Inside, the dawn liquid stays
// level in world space while the glass turns, so it sloshes; a twin filament rises with Kiro's voice; thinking orbits
// three motes; listening rings the liquid from the side facing the person. Below the orb, a soft shadow and a caustic
// land on an implied table, and while Kiro speaks the caustic takes the shape of Kiro's mark.
//
// The canvas is premultiplied and transparent: it only adds light (and the shadow), so the call screen's own
// background shows through the clear glass. Framing assumes the canvas overhangs the orb box as set in
// CallOrb.module.css (`[data-renderer="depth"] .material`).

const untouched: OrbContact = { x: 0, y: 0, hover: 0, press: 0 };

const vertex = `
attribute vec2 position;
void main() { gl_Position = vec4(position, 0., 1.); }
`;

const fragment = `
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
uniform vec2 res;
uniform float clock;
uniform vec4 sound;    // level, bass, midrange, treble
uniform vec4 activity; // speaking, listening, thinking, onset
uniform vec4 misc;     // crest travel, breath, arrive, -
uniform vec4 body;     // lift, squash, microphone, liquid clock
uniform vec4 dent;     // object-space point, press
uniform vec4 hover;    // world xy, hover, scale
uniform vec2 slosh;
uniform mat3 rot;      // object -> world
uniform mat3 inv;      // world -> object

// Kiro dawn, linearised from apricot #ffc9a0, rose #f39bab, lilac #ad9cf2, dusk #7462d6, cream #fff7ef.
#define APRICOT vec3(1.,.592,.358)
#define ROSE vec3(.900,.335,.416)
#define LILAC vec3(.425,.340,.891)
#define DUSK vec3(.177,.122,.680)
#define CREAM vec3(1.,.933,.867)
#define FLOORY -1.42
#define FOCAL 3.0
#define LIFT_UV .091

float g(float x,float w){x/=w;return exp(-x*x);}

// Kiro's mark: a circle with one squared corner (bottom left).
float mark(vec2 p){
  float c=length(p)-1.;
  vec2 b=p-vec2(-.5);
  float r=(b.x<0.&&b.y<0.)?.3:0.;
  vec2 q=abs(b)-vec2(.5)+r;
  return min(c,min(max(q.x,q.y),0.)+length(max(q,0.))-r);
}

float sdf(vec3 p){
  float s=hover.w;p/=s;
  float sq=body.y;
  vec3 sc=vec3(inversesqrt(sq),sq,inversesqrt(sq));
  vec3 q=p/sc;
  float d=length(q)-1.;
  vec3 dd=q-dent.xyz;
  d+=dent.w*.12*exp(-dot(dd,dd)*9.);
  d+=activity.w*.016*sin(6.*q.y-clock*11.)*smoothstep(-.2,.9,q.y+.5);
  return d*min(min(sc.x,sc.y),sc.z)*s;
}
vec3 normalAt(vec3 p){
  const vec2 e=vec2(.0015,-.0015);
  return normalize(e.xyy*sdf(p+e.xyy)+e.yyx*sdf(p+e.yyx)+e.yxy*sdf(p+e.yxy)+e.xxx*sdf(p+e.xxx));
}
float swell(){return clamp(.75*sound.x+.2*sound.y+.15*activity.w,0.,1.)*activity.x;}

// Studio lights only; the page itself is the dark room.
vec3 env(vec3 d){
  vec3 c=vec3(0.);
  if(d.z>-.25){
    vec2 a=d.xy-vec2(-.46,.60);
    c+=CREAM*smoothstep(.36,.26,abs(a.x))*smoothstep(.17,.09,abs(a.y))*2.4;
    c+=mix(ROSE,CREAM,.5)*smoothstep(.11,.05,length(d.xy-vec2(.38,.70)))*1.2;
  }
  c+=LILAC*1.5*smoothstep(.07,.02,abs(d.x-.86))*smoothstep(.55,.35,abs(d.y-.08))*step(d.z,.35);
  c+=ROSE*.55*smoothstep(.07,.02,abs(d.x+.9))*smoothstep(.5,.3,abs(d.y+.05))*step(d.z,.2);
  c+=APRICOT*.12*smoothstep(-.05,-.5,d.y)+LILAC*.10*smoothstep(.6,1.,d.y);
  return c;
}

// Light on the implied table (rgb) and the orb's shadow (a).
vec4 table(vec3 q,vec3 rd){
  vec2 rel=q.xz;
  float gap=body.x-1.-FLOORY;
  float soft=.42+gap*.8;
  float r=length(rel*vec2(1.,1.25));
  float shadow=.55*exp(-r*r/(soft*soft));
  float sw=swell();
  float cr=length((rel-vec2(-.04,.22))*vec2(1.,1.7));
  float power=.10+.55*sw+.7*activity.w+.35*activity.y*body.z+.08*misc.y;
  vec3 hue=mix(mix(APRICOT,ROSE,smoothstep(-.5,.1,q.x)),LILAC,smoothstep(0.,.6,q.x));
  vec2 lq=vec2(rel.x+.04,-(rel.y-.22)*1.7)/(.46+.10*sw);
  float ld=mark(lq);
  float shape=smoothstep(.05,-.12,ld)*.55+g(ld,.07)*.9;
  float markOn=smoothstep(.05,.45,sw+activity.w*.6)*activity.x;
  vec3 c=hue*mix(g(cr,.30+.12*sw),shape,markOn)*power*.55*misc.z;
  c+=mix(CREAM,APRICOT,.4)*g(cr,.08+.05*sw)*power*.35*misc.z;
  float echo=.16+.62*misc.x;
  c+=mix(APRICOT,LILAC,smoothstep(-.3,.3,q.x))*g(cr-echo,.04+.05*misc.x)*activity.w*(1.-misc.x)*.9;
  vec3 up=vec3(rd.x,-rd.y,rd.z);
  vec3 oc=vec3(0.,body.x,0.)-q;
  float dl=length(cross(oc,up));
  c+=mix(ROSE,LILAC,.5)*exp(-dl*dl/.35)*(.05+.10*sw)*misc.z*step(0.,dot(oc,up));
  float fade=exp(-length(q.xz)*.45);
  return vec4(c*fade,shadow*fade);
}
vec3 behind(vec3 ro,vec3 rd){
  vec3 c=env(rd)*.3;
  if(rd.y<-.001) c+=table(ro+rd*((FLOORY-ro.y)/rd.y),rd).rgb;
  return c;
}

// Emission and density inside the glass at object-space point po.
void inside(vec3 po,inout vec3 em,out float density){
  vec3 pw=rot*po;
  float t=body.w;
  vec2 xz=pw.xz;
  float sw=swell();
  float base=mix(-1.1,-.36,misc.z)+.11*activity.y*body.z+.05*activity.x*sound.x+dot(slosh,xz);
  float wave=(.020*sin(3.1*xz.x-1.2*t+.7*xz.y)+.013*sin(4.3*xz.y+.9*t))*(1.+1.6*sw);
  float crest=activity.w*.10*g(xz.x-(misc.x*2.-1.)*.95,.22);
  float rr=length(xz-vec2(0.,.5));
  float ring=activity.y*(.008+.05*body.z)*sin(17.*rr-10.*clock)*exp(-2.4*rr);
  float vortex=activity.z*.17*(dot(xz,xz)-.32);
  float y=pw.y-(base+wave+crest+ring+vortex);
  float liquid=smoothstep(.02,-.02,y);
  float ang=atan(xz.y,xz.x)+activity.z*clock*1.5;
  vec3 lc=mix(mix(APRICOT,ROSE,smoothstep(-.8,.05,xz.x)),LILAC,smoothstep(0.,.85,xz.x));
  lc=mix(lc,mix(ROSE,LILAC,.5+.5*sin(ang*2.+length(xz)*6.)),activity.z*.7);
  lc=mix(lc,DUSK,smoothstep(0.,-.55,y)*.65);
  em+=lc*liquid*(.55+.25*misc.y+.6*sw)*misc.z;
  em+=CREAM*g(y,.022)*(.45+1.4*activity.w+.4*activity.y*body.z)*misc.z;
  density=liquid*2.4;

  float lift=.24+.62*sw+.04*sin(.6*clock);
  float along=(pw.y-base)/lift;
  if(along>-.05&&along<1.1){
    float a=clamp(along,0.,1.);
    vec2 axis=vec2((.10*sin(2.4*a+.7*t)+.06*sin(.5*t))*a,.06*cos(1.9*a+.5*t)*a);
    float tw=a*5.2-t*1.7;
    vec2 off=(.015+.10*sw)*sin(3.1416*a)*vec2(cos(tw),sin(tw));
    float w=.016+.034*sw*(1.-a)+.012*sound.y*activity.x;
    float fade=smoothstep(-.05,.06,along)*(1.-smoothstep(.7,1.08,along));
    float presence=(.35+.65*sw+.15*misc.y*(1.-activity.x))*smoothstep(.55,.85,misc.z);
    float warm=g(length(xz-axis-off),w),cool=g(length(xz-axis+off),w*.9);
    float knot=g(length(off),.025+.01*sw);
    em+=(mix(APRICOT,CREAM,.35)*warm+mix(LILAC,CREAM,.25)*cool+CREAM*knot*(warm+cool)*.8)*fade*presence*4.2;
    em+=mix(ROSE,LILAC,.4)*g(length(xz-axis),.10+.14*sw)*fade*presence*.6;
  }
  em+=mix(CREAM,APRICOT,.3)*g(length(pw-vec3(.06*sin(.5*t),base+lift,0.)),.07+.10*sw)*sw*3.;
  if(activity.z>.01){
    for(int i=0;i<3;i++){
      float fi=float(i);
      float a=clock*1.7+fi*2.0944;
      vec3 m=vec3(cos(a)*.55,.10+.12*sin(a*2.+fi),sin(a)*.55);
      float tl=.35+.25*fi;
      m.yz=mat2(cos(tl),-sin(tl),sin(tl),cos(tl))*m.yz;
      em+=mix(CREAM,i==1?LILAC:APRICOT,.35)*g(length(pw-m),.06)*activity.z*2.2;
    }
    em+=LILAC*g(length(pw.xz)-.55,.03)*g(pw.y-.1,.25)*activity.z*.25;
  }
  em+=ROSE*g(length(pw-vec3(0.,-.1,0.)),.5)*.06*(.6+misc.y)*misc.z;
  em+=(mix(ROSE,APRICOT,.3)*g(pw.x+.62,.35)+LILAC*g(pw.x-.6,.38))*g(pw.y-.15,.6)*.10*misc.z;
}

vec3 aces(vec3 x){return clamp((x*(2.51*x+.03))/(x*(2.43*x+.59)+.14),0.,1.);}
float hash(vec2 p){return fract(sin(dot(p,vec2(12.9898,78.233)))*43758.5453);}

void main(){
  vec2 uv=(gl_FragCoord.xy*2.-res)/min(res.x,res.y);
  uv.y-=LIFT_UV;
  vec3 ro=vec3(0.,.38,5.4);
  vec3 fw=normalize(-ro),rt=normalize(cross(fw,vec3(0.,1.,0.))),up=cross(rt,fw);
  vec3 rd=normalize(uv.x*rt+uv.y*up+FOCAL*fw);
  vec3 pos=vec3(0.,body.x,0.);
  vec3 roO=inv*(ro-pos),rdO=inv*rd;
  float pixel=2./min(res.x,res.y)*1.8;

  float b=dot(roO,rdO),h=b*b-dot(roO,roO)+1.69*hover.w*hover.w;
  float t=0.,nearest=9.;
  bool hit=false;
  if(h>0.){
    t=max(0.,-b-sqrt(h));
    float far=-b+sqrt(h);
    for(int i=0;i<64;i++){
      float d=sdf(roO+rdO*t);
      nearest=min(nearest,d);
      if(d<.0012){hit=true;break;}
      t+=d*.9;
      if(t>far)break;
    }
  }

  vec3 col;
  float alpha;
  if(hit){
    vec3 p=roO+rdO*t;
    vec3 n=normalAt(p);
    vec3 nW=rot*n;
    float facing=max(0.,dot(-rd,nW));
    float fres=.035+.965*pow(1.-facing,5.);
    vec3 refl=env(reflect(rd,nW));
    float spec=pow(max(0.,dot(reflect(rd,nW),normalize(vec3(-.5,.62,.6)))),220.)*5.;

    // Through the glass: march to the far wall, gathering the liquid and light inside.
    vec3 r=refract(rdO,n,1./1.45);
    vec3 q=p-n*.004;
    float len=0.;
    for(int i=0;i<32;i++){
      float d=sdf(q);
      if(d>-.0015&&len>.02)break;
      float s=max(-d,.014);
      q+=r*s;len+=s;
    }
    vec3 em=vec3(0.);
    float through=1.;
    float ds=len/16.;
    for(int i=0;i<16;i++){
      float de;
      vec3 e=vec3(0.);
      inside(p+r*(ds*(float(i)+.5)),e,de);
      em+=e*ds*through;
      through*=exp(-de*ds);
    }
    vec3 n2=normalAt(q);
    vec3 qW=rot*q+pos;
    vec3 out_=refract(r,-n2,1.45);
    vec3 trans;
    if(dot(out_,out_)<.01) trans=env(rot*reflect(r,-n2))*.6;
    else trans=vec3(behind(qW,rot*refract(r,-n2,1.43)).r,behind(qW,rot*out_).g,behind(qW,rot*refract(r,-n2,1.48)).b);
    vec3 inner=em+through*trans*exp(-len*vec3(.22,.34,.12));

    float sw=swell();
    float film=fract(dot(n,vec3(.9,1.3,.4))*.8+body.w*.06+(1.-facing)*1.3);
    vec3 sheen=mix(mix(APRICOT,ROSE,smoothstep(0.,.4,film)),mix(LILAC,DUSK,.3),smoothstep(.35,.9,film));
    col=mix(inner,refl,fres)+sheen*pow(1.-facing,2.4)*(.20+.30*sw)+CREAM*spec;
    float ang=acos(clamp(dot(n,normalize(inv*(ro-pos))),-1.,1.));
    col+=mix(CREAM,APRICOT,.35)*g(ang-misc.x*2.7,.10+.06*misc.x)*activity.w*(1.-misc.x*.6)*(.35+.4*fres);
    vec3 hp=rot*p+pos;
    col+=CREAM*hover.z*.10*g(length(hp.xy-hover.xy),.28)*(.4+.6*facing);
    alpha=.10+.28*pow(1.-facing,2.);
  } else {
    col=vec3(0.);
    alpha=0.;
    if(rd.y<-.001){
      vec4 tb=table(ro+rd*((FLOORY-ro.y)/rd.y),rd);
      col+=tb.rgb;
      alpha=tb.a;
    }
    float sw=swell();
    vec3 oc=ro-pos;
    float dr=max(0.,length(cross(rd,oc))-hover.w);
    vec3 halo=mix(mix(ROSE,APRICOT,.4),LILAC,smoothstep(-.6,.6,uv.x));
    col+=halo*exp(-dr*4.2)*(.05+.16*sw+.08*activity.y*body.z+.05*activity.z)*misc.z*step(0.,-dot(rd,oc));
    // Antialias the silhouette with a thin rim of glass light.
    float edge=1.-smoothstep(0.,1.6*pixel,max(nearest,0.));
    col+=mix(LILAC,CREAM,.35)*edge*.35*step(nearest,8.);
    alpha=max(alpha,edge*.2*step(nearest,8.));
  }
  // Light never reaches the canvas border, so the overhanging layer has no visible edge.
  vec2 border=min(gl_FragCoord.xy,res-gl_FragCoord.xy)/min(res.x,res.y);
  float window=smoothstep(0.,.16,border.x)*smoothstep(0.,.16,border.y);
  col*=window;
  alpha*=window;
  col=pow(aces(col*1.15),vec3(1./2.2));
  col+=(hash(gl_FragCoord.xy+fract(clock))-.5)/255.;
  col=max(col,0.);
  alpha=clamp(max(alpha,max(col.r,max(col.g,col.b))),0.,1.);
  gl_FragColor=vec4(min(col,vec3(alpha)),alpha);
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

const UNIFORMS = ["res", "clock", "sound", "activity", "misc", "body", "dent", "hover", "slosh", "rot", "inv"] as const;

export function createOrb3d(canvas: HTMLCanvasElement) {
  // Same attributes as orbGlass, so a parked canvas can serve either renderer.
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
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(position);
  gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0);
  const u = Object.fromEntries(UNIFORMS.map((name) => [name, gl.getUniformLocation(program, name)])) as
    Record<(typeof UNIFORMS)[number], WebGLUniformLocation | null>;
  const rot = new Float32Array(9);
  const inv = new Float32Array(9);
  const started = performance.now();

  return {
    draw(frame: OrbFrame, pose: OrbPose, pointer: OrbContact = untouched) {
      const width = gl.drawingBufferWidth, height = gl.drawingBufferHeight;
      if (width === 0 || height === 0) return;
      // R = Ry(yaw) · Rx(pitch) · Rz(roll), column-major; the inverse is its transpose.
      const cy = Math.cos(pose.yaw), sy = Math.sin(pose.yaw);
      const cp = Math.cos(pose.pitch), sp = Math.sin(pose.pitch);
      const cr = Math.cos(pose.roll), sr = Math.sin(pose.roll);
      rot.set([
        cy * cr + sy * sp * sr, cp * sr, -sy * cr + cy * sp * sr,
        -cy * sr + sy * sp * cr, cp * cr, sy * sr + cy * sp * cr,
        sy * cp, -sp, cy * cp,
      ]);
      for (let c = 0; c < 3; c++) for (let r = 0; r < 3; r++) inv[c * 3 + r] = rot[r * 3 + c];

      // Contact arrives in orb-box units, where the glass radius is .82 across and .87 down (box aspect 1.06).
      let px = pointer.x / .82, py = pointer.y / .87 - pose.lift;
      const reach = px * px + py * py;
      if (reach > .95) { const k = Math.sqrt(.95 / reach); px *= k; py *= k; }
      const pz = Math.sqrt(Math.max(0, 1 - px * px - py * py));

      gl.viewport(0, 0, width, height);
      gl.uniform2f(u.res, width, height);
      gl.uniform1f(u.clock, ((performance.now() - started) / 1000) % 600);
      gl.uniform4f(u.sound, frame.level, frame.low, frame.mid, frame.high);
      gl.uniform4f(u.activity, frame.speaking, frame.listening, frame.thinking, frame.onset);
      gl.uniform4f(u.misc, frame.travel, frame.breath, pose.arrive, 0);
      gl.uniform4f(u.body, pose.lift * pose.scale, pose.squash, pose.mic, pose.liquid);
      gl.uniform4f(u.dent,
        inv[0] * px + inv[3] * py + inv[6] * pz,
        inv[1] * px + inv[4] * py + inv[7] * pz,
        inv[2] * px + inv[5] * py + inv[8] * pz,
        pose.press);
      gl.uniform4f(u.hover, px, py + pose.lift, pointer.hover, pose.scale);
      gl.uniform2f(u.slosh, pose.sloshX, pose.sloshZ);
      gl.uniformMatrix3fv(u.rot, false, rot);
      gl.uniformMatrix3fv(u.inv, false, inv);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    },
    dispose() {
      gl.disableVertexAttribArray(position);
      gl.deleteBuffer(triangle);
      gl.deleteProgram(program);
    },
  };
}
