// Curtain Studio – the room preview's drawing (docs/adr/029). WebGL 2, no library.
//
// The room never moves, only the colours of its lights do. So the light is worked out once for every part of every light, with shadows and with
// what the walls send back (four bounces), and kept in a light map for each part. A frame then only adds these maps up, each times its colour.
// Light is counted in lumens and lux, so a lamp of 400 lm and a curtain of 60 lm stand in their real proportion.
const V = new URL(import.meta.url).search;
const { add, sub, mul, dot, cross, normalize, length, partsOf, partColour, LAYOUT } = await import(new URL(`./room_scene.js${V}`, import.meta.url).href);

/** The sum of a curtain's values that its board allows (docs/curtain-by-wire-pictures.md): its lumens are given for this much. */
const CURTAIN_SUM = 68000;
const GROUP = 8;
/** The colours of a show are drawn this much richer than calculated: the owner found the calculated ones pale (2026-12-28). Normal lamps keep theirs. */
const RICH = 0.25;
const QUICK = { direct: 2, bounces: [6, 6, 10], blur: 2 };
const FINE = { direct: 8, bounces: [12, 14, 18, 70], blur: 2 };
const FINEST = { direct: 20, bounces: [12, 14, 40, 280], blur: 2 }; // for the lamps that light the whole room, and strips that do it by way of the ceiling: their grain would be seen on every wall
const PER_DRAW = 8; // rays of one draw for direct light

const HEAD = `#version 300 es
precision highp float; precision highp int; precision highp sampler2D; precision highp sampler2DArray; precision highp usampler2D;
#define PI 3.14159265
`;
const FULL = HEAD + `void main(){ vec2 p=vec2((gl_VertexID<<1)&2, gl_VertexID&2); gl_Position=vec4(p*2.-1.,0.,1.); }`;

const RAYS = `
uniform sampler2D uBoxes, uGroups; uniform int uGroupCount;
vec3 turn(vec3 p, float c, float s){ return vec3(c*p.x-s*p.z, p.y, s*p.x+c*p.z); }
// The boxes of a bunch that a ray can meet before far: x is the first, y the one after the last.
ivec2 bunch(int g, vec3 o, vec3 k, float far){
  vec4 a=texelFetch(uGroups,ivec2(0,g),0), b=texelFetch(uGroups,ivec2(1,g),0); vec3 p=(a.xyz-o)*k, q=(b.xyz-o)*k, l=min(p,q), h=max(p,q);
  float n=max(max(l.x,l.y),l.z), f=min(min(h.x,h.y),h.z); return n<=f&&f>0.&&n<far?ivec2(a.w,b.w):ivec2(0);
}
bool blocked(vec3 o, vec3 d, float far){
  vec3 world=1./(d+1e-9);
  for(int g=0;g<uGroupCount;g++) for(ivec2 r=bunch(g,o,world,far);r.x<r.y;r.x++){ int i=r.x;
    vec4 a=texelFetch(uBoxes,ivec2(0,i),0), b=texelFetch(uBoxes,ivec2(1,i),0);
    vec3 ro=turn(o-a.xyz,a.w,b.w), k=1./(turn(d,a.w,b.w)+1e-9), m=ro*k, e=abs(k)*b.xyz;
    vec3 t1=-m-e, t2=-m+e; float n=max(max(t1.x,t1.y),t1.z), f=min(min(t2.x,t2.y),t2.z);
    if(n<=f && n>5e-4 && n<far) return true;
  }
  return false;
}
uvec2 pcg(uvec2 v){ v=v*1664525u+1013904223u; v.x+=v.y*1664525u; v.y+=v.x*1664525u; v^=v>>16u; v.x+=v.y*1664525u; v.y+=v.x*1664525u; v^=v>>16u; return v; }
vec2 noise2(ivec2 p, uint salt){ return vec2(pcg(uvec2(p)+salt*uvec2(7919u,104729u)))/4294967295.; }
vec2 spread(ivec2 p, int n, uint salt){ return fract(noise2(p,salt)+float(n)*vec2(.7548776662,.5698402910)); }
`;

// Direct light of one part of a light on every texel.
const DIRECT = HEAD + RAYS + `
uniform sampler2D uPosition, uNormal;
uniform int uKind, uFirst; uniform vec3 uAt, uRight, uDown, uFacing; uniform vec4 uTent; uniform float uPower, uBeam;
out vec4 light;
float tent(float u){ return u<.5 ? sqrt(2.*u)-1. : 1.-sqrt(2.-2.*u); }
void main(){
  ivec2 q=ivec2(gl_FragCoord.xy); vec4 P=texelFetch(uPosition,q,0); if(P.w<.5){ light=vec4(0); return; }
  vec3 n=texelFetch(uNormal,q,0).xyz, o=P.xyz+n*.0012; float sum=0.;
  for(int s=0;s<${PER_DRAW};s++){
    vec2 r=spread(q,uFirst+s,uint(uKind)+11u); vec3 at=uAt;
    if(uKind==1){ // a lamp: a small disc
      vec3 a=normalize(abs(uFacing.y)<.9?cross(uFacing,vec3(0,1,0)):cross(uFacing,vec3(1,0,0))), b=cross(uFacing,a);
      float k=.022*sqrt(r.x), w=6.2831853*r.y; at+=a*cos(w)*k+b*sin(w)*k;
    } else if(uKind!=2){
      float u=uTent.z>0.?uTent.x+tent(r.x)*uTent.z:r.x, v=uTent.w>0.?uTent.y+tent(r.y)*uTent.w:r.y;
      if(u<0.||u>1.||v<0.||v>1.) continue;
      at+=uRight*u+uDown*v;
    }
    float share=1.;
    if(uKind==2){ // a strip: equal steps of the angle in which a point sees it, because its nearest part gives most of the light. It is 1 cm wide: a thin line would throw shadows with a hard edge
      float L=length(uRight), a=uTent.z>0.?max(0.,uTent.x-uTent.z):0., b=uTent.z>0.?min(1.,uTent.x+uTent.z):1.; vec3 w=uRight/L, h=o-uAt; float foot=dot(h,w), D=max(length(h-w*foot),.002);
      float t0=atan((a*L-foot)/D), t1=atan((b*L-foot)/D), t=D*tan(mix(t0,t1,r.x)), u=(foot+t)/L;
      at=uAt+uRight*u+normalize(cross(w,uFacing))*(r.y-.5)*.01; share=(uTent.z>0.?max(0.,1.-abs(u-uTent.x)/uTent.z)/uTent.z:1.)*(t1-t0)*(D*D+t*t)/(D*L);
    }
    vec3 d=at-o; float dd=dot(d,d), far=sqrt(dd); d/=far; float c=dot(n,d); if(c<=0.) continue;
    float power=uPower*share;
    if(uKind==1){ float w=acos(clamp(dot(-d,uFacing),-1.,1.)); if(w>1.5) continue; power*=exp(-.693147*(w/uBeam)*(w/uBeam))+.012*cos(w); }
    else if(uKind==2||uKind==3){ float e=dot(-d,uFacing); if(e<=0.) continue; power*=e; }
    if(blocked(o,d,far-.004)) continue;
    sum+=power*c/max(dd,4e-4);
  }
  light=vec4(vec3(sum/float(${PER_DRAW})),1.);
}`;

// Two rays from every texel, in directions a matt surface weighs evenly: where in the light map they end.
const TRACE = HEAD + RAYS + `
uniform sampler2D uPosition, uNormal, uTable; uniform usampler2D uSource; uniform int uFirst;
layout(location=0) out uvec4 hits;
uvec2 follow(vec3 o, vec3 d){
 for(int mirrors=0;mirrors<3;mirrors++){
  float best=1e9; int box=-1, axis=0; vec3 Q=vec3(0), H=vec3(1), D=vec3(1), world=1./(d+1e-9); vec2 T=vec2(1,0);
  for(int g=0;g<uGroupCount;g++) for(ivec2 r=bunch(g,o,world,best);r.x<r.y;r.x++){ int i=r.x;
    vec4 a=texelFetch(uBoxes,ivec2(0,i),0), b=texelFetch(uBoxes,ivec2(1,i),0);
    vec3 ro=turn(o-a.xyz,a.w,b.w), rd=turn(d,a.w,b.w)+1e-9, k=1./rd, m=ro*k, e=abs(k)*b.xyz;
    vec3 t1=-m-e, t2=-m+e; float n=max(max(t1.x,t1.y),t1.z), f=min(min(t2.x,t2.y),t2.z);
    if(n<=f && n>5e-4 && n<best){ best=n; box=i; axis=n==t1.x?0:n==t1.y?1:2; Q=ro+rd*n; H=b.xyz; D=rd; T=vec2(a.w,b.w); }
  }
  if(box<0) return uvec2(65535u);
  int side=axis*2+(D[axis]>0.?1:0);
  vec4 chart=texelFetch(uTable,ivec2(side,box),0);
  if(chart.z<-1.5){ // a mirror
    vec3 n=vec3(0); n[axis]=D[axis]>0.?-1.:1.; n=turn(n,T.x,-T.y); o+=d*best+n*.0012; d=reflect(d,n); continue;
  }
  if(chart.z<0.) return uvec2(65535u);
  vec3 g=Q/(2.*H); vec2 st=side==0?vec2(-g.z,g.y):side==1?vec2(g.z,g.y):side==2?vec2(g.x,-g.z):side==3?vec2(g.x,g.z):side==4?vec2(g.x,g.y):vec2(-g.x,g.y);
  ivec2 t=clamp(ivec2(floor(chart.xy+(st+.5)*chart.zw)),ivec2(0),textureSize(uSource,0)-1);
  return texelFetch(uSource,t,0).xy;
 }
 return uvec2(65535u);
}
vec3 round_(vec3 n, vec2 r){
  vec3 a=normalize(abs(n.y)<.9?cross(n,vec3(0,1,0)):cross(n,vec3(1,0,0))), b=cross(n,a); float k=sqrt(r.x), w=6.2831853*r.y;
  return normalize(a*cos(w)*k+b*sin(w)*k+n*sqrt(max(0.,1.-r.x)));
}
void main(){
  ivec2 q=ivec2(gl_FragCoord.xy); vec4 P=texelFetch(uPosition,q,0); if(P.w<.5){ hits=uvec4(65535u); return; }
  vec3 n=texelFetch(uNormal,q,0).xyz, o=P.xyz+n*.0012;
  hits=uvec4(follow(o,round_(n,spread(q,uFirst,97u))),follow(o,round_(n,spread(q,uFirst+1,97u))));
}`;

const outs = (n, name = "o") => Array.from({ length: n }, (_, i) => `layout(location=${i}) out vec4 ${name}${i};`).join("\n");
const each = (n, code) => Array.from({ length: n }, (_, i) => code(i)).join("\n");

// The light that those places send back, for a group of parts at once.
const gather = (n) => HEAD + `
uniform usampler2D uHits; uniform sampler2D uAlbedo; uniform sampler2DArray uDirect, uBefore; uniform float uAgain;
${outs(n)}
void main(){
  uvec4 h=texelFetch(uHits,ivec2(gl_FragCoord.xy),0);
  ${each(n, (i) => `o${i}=vec4(0,0,0,1);`)}
  for(int k=0;k<2;k++){
    ivec2 t=ivec2(k==0?h.xy:h.zw); if(t.x==65535) continue;
    vec3 a=texelFetch(uAlbedo,t,0).rgb*.5;
    ${each(n, (i) => `o${i}.rgb+=a*(texelFetch(uDirect,ivec3(t,${i}),0).rgb+uAgain*texelFetch(uBefore,ivec3(t,${i}),0).rgb);`)}
  }
}`;
// What came back is soft, so its grain can be evened out between texels of the same surface.
const blur = (n) => HEAD + `
uniform sampler2D uPosition, uNormal; uniform usampler2D uSource; uniform sampler2DArray uBefore; uniform int uStep;
${outs(n)}
void main(){
  ivec2 q=ivec2(gl_FragCoord.xy); vec4 P=texelFetch(uPosition,q,0); vec3 N=texelFetch(uNormal,q,0).xyz; float sum=0.;
  ${each(n, (i) => `o${i}=vec4(0);`)}
  if(P.w<.5) return;
  for(int y=-2;y<=2;y++) for(int x=-2;x<=2;x++){
    ivec2 t=clamp(q+ivec2(x,y)*uStep,ivec2(0),textureSize(uPosition,0)-1); vec4 p=texelFetch(uPosition,t,0); if(abs(p.w-P.w)>.5) continue;
    vec3 d=p.xyz-P.xyz; float same=dot(N,texelFetch(uNormal,t,0).xyz);
    if(P.w>1.5?same<.75||dot(d,d)>.012:same<.99||abs(dot(d,N))>.004||dot(d,d)>.2) continue; // samples of a model lie on a curve
    float w=(3.-abs(float(x)))*(3.-abs(float(y))); sum+=w;
    ${each(n, (i) => `o${i}+=w*texelFetch(uBefore,ivec3(t,${i}),0);`)}
  }
  ${each(n, (i) => `o${i}/=sum;`)}
}`;
// The finished maps of a group. Right behind the curtain its direct light is left out here: SCENE adds it LED by LED.
const finish = (n) => HEAD + `
uniform sampler2D uNormal; uniform sampler2DArray uDirect, uBefore; uniform float uOwn[${n}];
${outs(n)}
void main(){
  ivec2 q=ivec2(gl_FragCoord.xy); float behind=texelFetch(uNormal,q,0).w;
  ${each(n, (i) => `o${i}=vec4(texelFetch(uDirect,ivec3(q,${i}),0).rgb*(1.-behind*uOwn[${i}])+texelFetch(uBefore,ivec3(q,${i}),0).rgb,1.);`)}
}`;

const sumUp = (n) => HEAD + `
uniform sampler2DArray uMaps; uniform usampler2D uSource; uniform vec3 uColour[${n}];
out vec4 o;
void main(){
  ivec2 q=ivec2(texelFetch(uSource,ivec2(gl_FragCoord.xy),0).xy); vec3 e=vec3(0);
  for(int i=0;i<${n};i++){ vec3 c=uColour[i]; if(c.r+c.g+c.b>0.) e+=c*texelFetch(uMaps,ivec3(q,i),0).rgb; }
  o=vec4(e,1.);
}`;

const SCENE_VERTEX = HEAD + `
layout(location=0) in vec3 aP; layout(location=1) in vec3 aN; layout(location=2) in vec2 aX; layout(location=3) in vec2 aY; layout(location=4) in vec2 aZ; layout(location=5) in vec3 aShare;
layout(location=6) in vec3 aMetres; layout(location=7) in vec3 aImage; layout(location=8) in vec3 aColour; layout(location=9) in vec4 aKind;
uniform mat4 uView; uniform sampler2D uLight; out vec3 P, N, C, share, given; out vec2 ux, uy, uz, m, onImage; out float shade; flat out vec4 kind; flat out float image;
void main(){
  // A corner of a model brings its light along: its three places are samples, and what lies between two of them in the map is something else.
  given=vec3(0); if(aKind.w>1.5) given=max(textureLod(uLight,aX,0.).rgb,0.)*aShare.x+max(textureLod(uLight,aY,0.).rgb,0.)*aShare.y+max(textureLod(uLight,aZ,0.).rgb,0.)*aShare.z;
  P=aP; N=aN; ux=aX; uy=aY; uz=aZ; share=aShare; m=aMetres.xy; shade=aMetres.z; onImage=aImage.xy; image=aImage.z; C=aColour; kind=aKind; gl_Position=uView*vec4(aP,1.); }`;
const SCENE = HEAD + RAYS + `
in vec3 P, N, C, share, given; in vec2 ux, uy, uz, m, onImage; in float shade; flat in vec4 kind; flat in float image;
uniform sampler2DArray uImages; uniform int uImagesThere, uMirrorThere; uniform sampler2D uMirror; uniform vec4 uPlane;
uniform sampler2D uLight, uLeds; uniform vec3 uEye, uAt, uRight, uDown; uniform float uLed; uniform int uCurtain, uShine;
out vec4 o;
float hash(vec2 p){ return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453); }
float value(vec2 p){ vec2 i=floor(p), f=fract(p); f=f*f*(3.-2.*f); return mix(mix(hash(i),hash(i+vec2(1,0)),f.x),mix(hash(i+vec2(0,1)),hash(i+vec2(1,1)),f.x),f.y); }
float grain(vec2 p){ return value(p)*.55+value(p*2.7+7.)*.3+value(p*6.1+3.)*.15; }
vec3 surface(){
  int k=int(kind.x+.5); vec2 p=m*kind.z; float px=length(fwidth(m)); vec3 c=C;
  if(image>=0.&&uImagesThere==1){
    if(k!=1) return texture(uImages,vec3(onImage.x,1.-onImage.y,image)).rgb;
    // Boards from a picture that has four of them side by side: which one, and from where on, differs from board to board.
    float row=floor(p.x/.193), shift=hash(vec2(row,3.))*1.2, board=floor((p.y+shift)/1.2), pick=hash(vec2(row,board)), x=fract(p.x/.193);
    vec2 e=vec2(min(x,1.-x)*.193, min(fract((p.y+shift)/1.2),1.-fract((p.y+shift)/1.2))*1.2);
    vec2 dx=vec2(dFdx(p.x)/.772,dFdx(p.y)/.7), dy=vec2(dFdy(p.x)/.772,dFdy(p.y)/.7);
    vec3 wood=textureGrad(uImages,vec3((floor(pick*4.)+clamp(x,.02,.98))*.25,(p.y+shift)/.7+pick*7.,image),dx,dy).rgb;
    return wood*(.93+.14*hash(vec2(board,row+9.)))*mix(.62,1.,smoothstep(.0006,.0016+px,min(e.x,e.y)));
  }
  if(k==1){ // boards, 19 cm wide, their length along v
    float row=floor(p.x/.193), shift=hash(vec2(row,3.))*1.4, board=floor((p.y+shift)/1.4), tint=hash(vec2(row,board));
    vec2 e=vec2(abs(fract(p.x/.193)-.5)*.193, abs(fract((p.y+shift)/1.4)-.5)*1.4), gap=vec2(.0965,.7)-e;
    float fine=mix(grain(vec2(p.x*70.+tint*40.,p.y*4.+tint*9.)),.5,smoothstep(.004,.02,px));
    c*=.86+.16*tint+.22*(fine-.5); c*=mix(.55,1.,smoothstep(.0008,.0022+px,min(gap.x,gap.y)));
  } else if(k==2){ // veneer, its grain along v
    float fine=mix(grain(vec2(p.x*90.,p.y*5.)),.5,smoothstep(.004,.02,px)), wide=grain(vec2(p.x*14.+value(p*3.)*1.5,p.y*1.1));
    c*=.72+.34*wide+.26*(fine-.3);
  } else if(k==3){ c*=.92+.16*mix(grain(p*420.),.5,smoothstep(.001,.006,px)); }
  else if(k==4){ // a venetian blind: slats of 4.2 cm and three tapes
    float s=fract(p.y/.042), soft=clamp(px/.02,0.,1.), slat=mix(smoothstep(0.,.18,s)*(1.-.75*smoothstep(.62,1.,s)),.62,soft);
    c*=.25+1.35*slat; float tape=abs(fract(p.x/.5)-.5)*.5; c*=mix(.45,1.,smoothstep(.016,.019+px,tape));
  } else if(k==5){ // battens of 2 cm with gaps of 2 cm
    float s=abs(fract(p.x/.04)-.5)*2., soft=clamp(px/.025,0.,1.); c*=mix(mix(1.05,.2,smoothstep(.45,.58,s)),.62,soft);
  } else if(k==7){ c*=.78+.4*mix(grain(p*150.),.5,smoothstep(.003,.012,px))*(.8+.4*value(p*9.)); }
  return c;
}
void main(){
  if(uMirrorThere==1&&int(kind.x+.5)==8&&dot(N,uPlane.xyz)>.999&&abs(dot(P,uPlane.xyz)-uPlane.w)<.004){ o=vec4(C*texelFetch(uMirror,ivec2(gl_FragCoord.xy),0).rgb,1.); return; }
  vec3 n=normalize(N), c=surface()*shade, e=max(texture(uLight,ux).rgb,0.);
  if(kind.w>1.5) e=given;
  else if(share.x<.999) e=(e*share.x+max(texture(uLight,uy).rgb,0.)*share.y+max(texture(uLight,uz).rgb,0.)*share.z)/(share.x+share.y+share.z);
  vec3 across=normalize(uRight), along=normalize(uDown); float w=length(uRight), h=length(uDown);
  if(uCurtain==1&&kind.w>.5&&kind.w<1.5){ // the LEDs right in front of this surface, one by one
    vec2 at=vec2(dot(P-uAt,across)/w,dot(P-uAt,along)/h)*19.; ivec2 mid=ivec2(floor(at+.5));
    for(int y=-3;y<=3;y++) for(int x=-3;x<=3;x++){
      ivec2 q=mid+ivec2(x,y); if(q.x<0||q.y<0||q.x>19||q.y>19) continue;
      vec2 off=(vec2(q)-at)/3.5; float near=max(0.,1.-dot(off,off)); if(near<=0.) continue; // fades out, or the last row of LEDs would draw a step
      vec3 d=uAt+uRight*float(q.x)/19.+uDown*float(q.y)/19.-P; float dd=dot(d,d); e+=texelFetch(uLeds,q,0).rgb*uLed*min(1.,near*2.)*max(0.,dot(n,d))/(dd*sqrt(dd));
    }
  }
  vec3 l=c*e/PI;
  if(uShine==1&&uCurtain==1&&kind.y>0.){ // a soft reflection of the curtain
    vec3 v=normalize(P-uEye), r=reflect(v,n), face=normalize(cross(uDown,uRight)); float into=dot(r,face), t=dot(uAt-P,face)/into;
    if(t>.02&&abs(into)>.02){
      vec3 H=P+r*t-uAt; vec2 s=vec2(dot(H,across)/w,dot(H,along)/h); float rough=mix(.34,.07,kind.y), spreadOut=rough*t/w;
      vec2 edge=smoothstep(vec2(-spreadOut-.02),vec2(spreadOut+.02),s)*smoothstep(vec2(-spreadOut-.02),vec2(spreadOut+.02),1.-s);
      if(edge.x*edge.y>.002&&!blocked(P+n*.002,r,t-.02)){
        float f=(.04+.96*pow(1.-max(0.,dot(-v,n)),5.))*min(1.,kind.y*1.6);
        l+=f*edge.x*edge.y*textureLod(uLeds,(s*19.+.5)/20.,clamp(log2(spreadOut*20.),0.,4.)).rgb*uLed/(w*h/361.);
      }
    }
  }
  o=vec4(l,1.);
}`;

// Points of light: the LEDs of the curtain. At least a pixel and a half wide, with their light kept.
const LED_VERTEX = HEAD + `
uniform mat4 uView; uniform vec3 uAt, uRight, uDown, uEye; uniform vec2 uPixels; uniform float uLed, uFocal; uniform sampler2D uLeds; out vec2 q; out vec3 L;
void main(){
  int i=gl_InstanceID; ivec2 t=ivec2(i%20,i/20); vec3 at=uAt+uRight*float(t.x)/19.+uDown*float(t.y)/19.;
  vec2 c=vec2((gl_VertexID&1)*2-1,(gl_VertexID>>1)*2-1); q=c; gl_Position=uView*vec4(at,1.);
  float real=.0035*uFocal/max(.05,gl_Position.w)*uPixels.y*.5, r=max(1.6,real); L=texelFetch(uLeds,t,0).rgb*uLed/(PI*.0035*.0035)*(real*real)/(r*r)*.8;
  if(max(L.r,max(L.g,L.b))<=0.) gl_Position=vec4(2.,2.,2.,1.); else gl_Position.xy+=c*r*2./uPixels*gl_Position.w;
}`;
const LED = HEAD + `in vec2 q; in vec3 L; out vec4 o; void main(){ float d=dot(q,q); o=vec4(L*exp(-2.6*d)*step(d,1.),1.); }`;

// Whatever glows by itself: strips, lamps and the picture on the screen.
const GLOW_VERTEX = HEAD + `
layout(location=0) in vec3 aP; layout(location=1) in vec2 aUv; uniform mat4 uView; uniform vec3 uAlong, uEye; uniform float uPoint; out vec2 uv;
void main(){
  uv=aUv; vec3 p=aP;
  if(dot(uAlong,uAlong)>0.) p+=normalize(cross(uAlong,uEye-aP))*max(.004,uPoint*distance(uEye,aP))*(aUv.y*2.-1.); // a strip turns to the eye and stays a pixel wide, or it would break into dashes
  gl_Position=uView*vec4(p,1.);
}`;
const GLOW = HEAD + `in vec2 uv; uniform sampler2D uPixels; uniform float uGlow; uniform int uRound; out vec4 o;
void main(){ float k=1.; if(uRound==1){ float d=length(uv-.5)*2.; k=1.-smoothstep(.85,1.,d); if(k<=0.) discard; } o=vec4(texture(uPixels,uRound==1?vec2(.5):uv).rgb*uGlow*k,1.); }`;
// The curtain's wires: clear cable, 2.5 mm wide, with two twisted silver cores. A strand is a ribbon that turns to the eye. It bends at its LEDs.
const WIRE_VERTEX = HEAD + `
uniform mat4 uView; uniform vec3 uAt, uRight, uDown, uEye; uniform vec2 uFrom, uAcross, uAlong, uLeast, uMost; uniform float uEven, uPerMetre; uniform sampler2D uLight; out vec3 E; out vec2 q; out float wide; flat out int strand;
vec3 place(float t){ float i=floor(t), s=float(strand), bow=fract(sin(i*12.9898+s*78.233)*43758.5453)*2.-1.; return uAt+uRight*s/19.+uDown*t/19.+normalize(uRight)*.007*bow*sin(PI*(t-i)); }
void main(){
  strand=gl_InstanceID; float t=float(gl_VertexID>>1)/4.-1., side=float(gl_VertexID&1)*2.-1.; vec3 p=place(t); vec4 middle=uView*vec4(p,1.);
  wide=.0025*uPerMetre/max(.05,middle.w); // in pixels; it is drawn at least 1.2 pixels wide, or it would break into dashes
  p+=normalize(cross(place(t+.02)-place(t-.02),uEye-p))*side*.00125*max(1.,1.2/wide); q=vec2(side,t); gl_Position=uView*vec4(p,1.);
  E=uEven>=0.?vec3(uEven):max(textureLod(uLight,clamp(uFrom+uAcross*float(strand)/19.+uAlong*t/19.,uLeast,uMost),0.).rgb,0.);
}`;
const WIRE = HEAD + `
in vec3 E; in vec2 q; in float wide; flat in int strand; uniform sampler2D uLeds; uniform vec3 uDown; uniform float uLed; out vec4 o;
void main(){
  // The light of the room, and of the LEDs above and below, which sit 3 mm off the wire's middle. It gives nothing by itself: in a dark room it must not be seen.
  vec3 e=E; int i=int(floor(q.y)); for(int k=max(0,i-1);k<=min(19,i+2);k++){ float d=max(.006,abs(q.y-float(k))*length(uDown)/19.), dd=d*d+9e-6; e+=texelFetch(uLeds,ivec2(strand,k),0).rgb*uLed*.003/(dd*sqrt(dd)); }
  float r=(abs(q.x)-.5)*2., core=1.-smoothstep(.55,.7,abs(r)), twist=.5+.5*sin(q.y*length(uDown)/19.*2100.+r*2.5), fine=smoothstep(4.,10.,wide);
  float back=mix(.55,mix(.30,.50+.35*twist*sqrt(max(0.,1.-r*r)),core),fine), part=mix(.8,mix(.35,1.,core),fine)*min(1.,wide/1.2); o=vec4(vec3(.98,.99,1.)*back*e/PI*part,part);
}`;

const DOWN = HEAD + `uniform sampler2D uFrom; uniform vec2 uStepSize; uniform float uFirstOne; out vec4 o;
vec3 at(vec2 p){ vec3 c=min(texture(uFrom,p).rgb,vec3(4000.)); return uFirstOne>0.?c/(1.+max(c.r,max(c.g,c.b))*uFirstOne):c; }
void main(){ vec2 p=gl_FragCoord.xy*uStepSize*2., s=uStepSize; o=vec4(at(p)*.25+(at(p+s*vec2(1,1))+at(p+s*vec2(-1,1))+at(p+s*vec2(1,-1))+at(p+s*vec2(-1,-1)))*.125+(at(p+s*vec2(2,0))+at(p-s*vec2(2,0))+at(p+s*vec2(0,2))+at(p-s*vec2(0,2)))*.0625,1.); }`;
const UP = HEAD + `uniform sampler2D uFrom; uniform vec2 uSize; uniform float uShare; out vec4 o;
void main(){ vec2 p=gl_FragCoord.xy/uSize, s=1./vec2(textureSize(uFrom,0)); vec3 c=vec3(0); for(int y=-1;y<=1;y++) for(int x=-1;x<=1;x++) c+=texture(uFrom,p+vec2(x,y)*s).rgb*float((2-abs(x))*(2-abs(y))); o=vec4(c/16.*uShare,1.); }`;
const SHOWN = HEAD + `uniform sampler2D uFrom, uHalo; uniform vec2 uSize; uniform float uExposure, uHaloShare, uRich; uniform vec3 uWhite; out vec4 o;
float hash(vec2 p){ return fract(sin(dot(p,vec2(12.9898,78.233)))*43758.5453); }
void main(){
  vec2 p=gl_FragCoord.xy/uSize; vec3 c=(texture(uFrom,p).rgb+texture(uHalo,p).rgb*uHaloShare)*uExposure*uWhite; float top=max(max(c.r,c.g),max(c.b,1e-6)), shown=1.-exp(-top);
  c=mix(c/top*shown,vec3(shown),.72*smoothstep(1.2,14.,top)); // bright colours turn pale, as they do for the eye and a camera
  c=max(mix(vec3(dot(c,vec3(.2126,.7152,.0722))),c,uRich),vec3(0));
  c=mix(c*12.92,1.055*pow(max(c,vec3(0)),vec3(1./2.4))-.055,step(.0031308,c)); o=vec4(c+(hash(gl_FragCoord.xy)-.5)/255.,1.);
}`;

function perspective(fov, aspect, near, far) {
  const f = 1 / Math.tan((fov * Math.PI) / 360);
  return [f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) / (near - far), -1, 0, 0, (2 * far * near) / (near - far), 0];
}
function lookAt(eye, look, up) {
  const z = normalize(sub(eye, look)), x = normalize(cross(up, z)), y = cross(z, x);
  return [x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0, -dot(x, eye), -dot(y, eye), -dot(z, eye), 1];
}
function times(a, b) {
  const o = new Array(16).fill(0);
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) for (let k = 0; k < 4; k++) o[c * 4 + r] += a[k * 4 + r] * b[c * 4 + k];
  return o;
}

/**
 * What a camera sees in a mirror: the room from behind the mirror. `view` puts a point where its mirror image is in the camera's picture, `eye` is where the
 * eye would be, and whatever is behind the mirror is cut off by the near plane. That lies a millimetre behind the mirror here: with a gap before it, a crack
 * showed where a wall meets the mirror, and the LEDs of the next room shone through.
 */
export function mirrored(camera, aspect, { n, far }) {
  const off = dot(n, camera.eye) - far, turn = lookAt(camera.eye, camera.look, camera.up || [0, 1, 0]), p = perspective(camera.fov, aspect, 0.04, 60);
  const flip = [0, 1, 2].flatMap((c) => [...[0, 1, 2].map((r) => (r === c) - 2 * n[r] * n[c]), 0]).concat(mul(n, 2 * far), 1), v = times(turn, flip);
  const N = [0, 1, 2].map((r) => v[r] * n[0] + v[4 + r] * n[1] + v[8 + r] * n[2]), plane = [...N, -(far - 0.001 + dot(N, [v[12], v[13], v[14]]))];
  const corner = [(Math.sign(plane[0]) + p[8]) / p[0], (Math.sign(plane[1]) + p[9]) / p[5], -1, (1 + p[10]) / p[14]], k = 2 / plane.reduce((sum, c, i) => sum + c * corner[i], 0);
  plane.forEach((c, i) => (p[i * 4 + 2] = c * k + (i === 2 ? 1 : 0)));
  return { view: times(p, v), eye: sub(camera.eye, mul(n, 2 * off)) };
}
/** The mirror that takes the most room in a picture, and where it is there in pixels: x, y (from below), width and height. Null when none is seen. */
export function mirrorIn(mirrors, camera, view, w, h) {
  let best = null;
  for (const mirror of mirrors) {
    if (dot(mirror.n, camera.eye) - mirror.far < 0.01) continue;
    const at = mirror.sheets.flat().map((p) => [0, 1, 3].map((r) => view[r] * p[0] + view[4 + r] * p[1] + view[8 + r] * p[2] + view[12 + r]));
    // A corner behind the camera has no place in the picture: then the mirror may be anywhere in it, if it is not all behind.
    const behind = at.some(([, , far]) => far < 0.05), reach = behind ? [0, 0, w, h] : [0, 1].flatMap((a) => Math.floor(Math.min(...at.map((q) => (q[a] / q[2] / 2 + 0.5) * [w, h][a]))) - 1).concat([0, 1].map((a) => Math.ceil(Math.max(...at.map((q) => (q[a] / q[2] / 2 + 0.5) * [w, h][a]))) + 1));
    if (at.every(([, , far]) => far < 0.05)) continue;
    const [x0, y0, x1, y1] = [Math.max(0, reach[0]), Math.max(0, reach[1]), Math.min(w, reach[2]), Math.min(h, reach[3])];
    if (x1 <= x0 || y1 <= y0 || (best && (x1 - x0) * (y1 - y0) <= best.area[2] * best.area[3])) continue;
    best = { mirror, area: [x0, y0, x1 - x0, y1 - y0] };
  }
  return best;
}

/**
 * Into how many maps at once this device draws. Its limits are not enough to know: a graphics chip can also limit the bytes of all maps
 * together, and then says only that the maps do not work. On an iPhone, the room stayed black for that reason (2026-12-28).
 */
export function widest(gl, most) {
  const texture = gl.createTexture(), frame = gl.createFramebuffer();
  const n = Math.min(most, gl.getParameter(gl.MAX_DRAW_BUFFERS), gl.getParameter(gl.MAX_COLOR_ATTACHMENTS));
  gl.bindTexture(gl.TEXTURE_2D_ARRAY, texture);
  gl.texStorage3D(gl.TEXTURE_2D_ARRAY, 1, gl.RGBA16F, 4, 4, n);
  gl.bindFramebuffer(gl.FRAMEBUFFER, frame);
  const works = (count) => {
    const all = Array.from({ length: n }, (_, i) => i);
    for (const i of all) gl.framebufferTextureLayer(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0 + i, i < count ? texture : null, 0, i < count ? i : 0);
    gl.drawBuffers(all.slice(0, count).map((i) => gl.COLOR_ATTACHMENT0 + i));
    return gl.checkFramebufferStatus(gl.FRAMEBUFFER) === gl.FRAMEBUFFER_COMPLETE;
  };
  let count = n;
  while (count > 1 && !works(count)) count = count >> 1;
  gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  gl.deleteFramebuffer(frame);
  gl.deleteTexture(texture);
  return count;
}

/** What a lamp's beam sends in its middle, in candela for one lumen. The same curve as in DIRECT. */
export function candelaPerLumen(beam) {
  const half = (beam * Math.PI) / 360, N = 2000, top = 1.5;
  let sum = 0;
  for (let i = 0; i < N; i++) {
    const w = ((i + 0.5) / N) * top;
    sum += (Math.exp(-Math.LN2 * (w / half) ** 2) + 0.012 * Math.cos(w)) * Math.sin(w) * (top / N);
  }
  return 1 / (2 * Math.PI * sum);
}

export class RoomView3D {
  constructor(canvas, { onProgress } = {}) {
    this.canvas = canvas;
    this.onProgress = onProgress || (() => {});
    const gl = (this.gl = canvas.getContext("webgl2", { antialias: false, alpha: false, powerPreference: "high-performance" }));
    if (!gl) throw new Error("This browser cannot show the room: it has no WebGL 2.");
    this.small = !!gl.getExtension("EXT_color_buffer_float"); // then a picture can have 4 bytes a pixel in place of 8
    if (!this.small && !gl.getExtension("EXT_color_buffer_half_float")) throw new Error("This device's graphics cannot store the room's light (no half-float buffers).");
    gl.getExtension("OES_texture_float_linear");
    this.group = widest(gl, GROUP);
    this.programs = {};
    this.pixels = {};
    this.colours = [];
    this.exposure = 0;
    this.adapt = true;
    this.eyeLight = null;
    this.shine = true;
    this.resting = false;
    this.rich = RICH;
    this.quota = 6;
    this.empty = gl.createVertexArray();
    canvas.addEventListener("webglcontextlost", (e) => {
      e.preventDefault();
      this.lost = true;
      this.onProgress({ lost: true });
    });
  }

  // ------------------------------------------------------------ small helpers
  _program(name, vertex, fragment) {
    if (this.programs[name]) return this.programs[name];
    const gl = this.gl, program = gl.createProgram();
    for (const [type, code] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
      const s = gl.createShader(type);
      gl.shaderSource(s, code);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS) && !gl.isContextLost()) throw new Error(`The room's drawing program “${name}” failed: ${gl.getShaderInfoLog(s)}`);
      gl.attachShader(program, s);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS) && !gl.isContextLost()) throw new Error(`The room's drawing program “${name}” failed: ${gl.getProgramInfoLog(program)}`);
    const places = {};
    for (let i = 0; i < gl.getProgramParameter(program, gl.ACTIVE_UNIFORMS); i++) {
      const u = gl.getActiveUniform(program, i);
      places[u.name.replace(/\[0\]$/, "")] = gl.getUniformLocation(program, u.name);
    }
    return (this.programs[name] = { program, places });
  }
  /** Use a program with its values: numbers, vectors, and textures as [texture, target]. `int` values are marked by a wrapper {i: n}. */
  _use(p, values) {
    const gl = this.gl;
    gl.useProgram(p.program);
    let unit = 0;
    for (const [name, v] of Object.entries(values)) {
      const at = p.places[name];
      if (at === undefined) continue;
      if (v && v.texture) {
        gl.activeTexture(gl.TEXTURE0 + unit);
        gl.bindTexture(v.array ? gl.TEXTURE_2D_ARRAY : gl.TEXTURE_2D, v.texture);
        gl.uniform1i(at, unit++);
      } else if (v && v.i !== undefined) gl.uniform1i(at, v.i);
      else if (typeof v === "number") gl.uniform1f(at, v);
      else if (v.length === 2) gl.uniform2fv(at, v);
      else if (v.length === 3) gl.uniform3fv(at, v);
      else if (v.length === 4) gl.uniform4fv(at, v);
      else if (v.length === 16) gl.uniformMatrix4fv(at, false, v);
      else if (v.floats) gl.uniform1fv(at, v.floats);
      else if (v.vectors) gl.uniform3fv(at, v.vectors);
    }
  }
  _texture(format, type, inside, w, h, data = null, { smooth = false, layers = 0, mips = false } = {}) {
    const gl = this.gl, target = layers ? gl.TEXTURE_2D_ARRAY : gl.TEXTURE_2D, texture = gl.createTexture();
    gl.bindTexture(target, texture);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    if (layers) gl.texStorage3D(target, 1, inside, w, h, layers);
    else if (data || mips) gl.texImage2D(target, 0, inside, w, h, 0, format, type, data);
    else gl.texStorage2D(target, 1, inside, w, h);
    gl.texParameteri(target, gl.TEXTURE_MIN_FILTER, mips ? gl.LINEAR_MIPMAP_LINEAR : smooth ? gl.LINEAR : gl.NEAREST);
    gl.texParameteri(target, gl.TEXTURE_MAG_FILTER, smooth || mips ? gl.LINEAR : gl.NEAREST);
    gl.texParameteri(target, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(target, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    return { texture, array: !!layers, w, h, frames: new Map() };
  }
  /** Draw into a texture, or into some layers of one. */
  _into(t, layers = null) {
    const gl = this.gl, key = layers ? layers.join() : "", known = t.frames.get(key);
    if (known) gl.bindFramebuffer(gl.FRAMEBUFFER, known);
    else {
      const f = gl.createFramebuffer();
      t.frames.set(key, f);
      gl.bindFramebuffer(gl.FRAMEBUFFER, f);
      if (layers) {
        layers.forEach((layer, i) => layer >= 0 && gl.framebufferTextureLayer(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0 + i, t.texture, 0, layer));
        gl.drawBuffers(layers.map((layer, i) => (layer >= 0 ? gl.COLOR_ATTACHMENT0 + i : gl.NONE)));
      } else gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t.texture, 0);
      if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE && !gl.isContextLost()) throw new Error("This device's graphics cannot show the room's light.");
    }
    gl.viewport(0, 0, t.w, t.h);
  }
  _drop(t) {
    if (!t) return;
    for (const f of t.frames.values()) this.gl.deleteFramebuffer(f);
    this.gl.deleteTexture(t.texture);
  }
  _cover() {
    this.gl.bindVertexArray(this.empty);
    this.gl.drawArrays(this.gl.TRIANGLES, 0, 3);
  }

  // ------------------------------------------------------------ the room
  /** Take a scene (buildScene) and start to work out its light. */
  setScene(scene) {
    const gl = this.gl, n = scene.size;
    for (const t of Object.values(this.maps || {})) this._drop(t);
    for (const g of this.glows || []) {
      gl.deleteBuffer(g.buffer);
      gl.deleteVertexArray(g.vao);
      this._drop(g.pixels);
    }
    this.scene = scene;
    this.lights = scene.room.lights;
    this.parts = [];
    this.partsOfLight = {};
    for (const light of this.lights) this.partsOfLight[light.id] = partsOf(light).map((part) => (this.parts.push({ light, part }), this.parts.length - 1));
    const float = (w, h, data) => this._texture(gl.RGBA, gl.FLOAT, gl.RGBA32F, w, h, data);
    const half = (layers) => this._texture(gl.RGBA, gl.HALF_FLOAT, gl.RGBA16F, n, n, null, { layers });
    this.maps = {
      boxes: float(2, scene.boxCount, scene.boxes), groups: float(2, scene.groupCount, scene.groups), table: float(6, scene.boxCount, scene.table), position: float(n, n, scene.position), normal: float(n, n, scene.normal), albedo: float(n, n, scene.albedo),
      source: this._texture(gl.RG_INTEGER, gl.UNSIGNED_SHORT, gl.RG16UI, n, n, scene.source), hits: this._texture(gl.RGBA_INTEGER, gl.UNSIGNED_SHORT, gl.RGBA16UI, n, n),
      direct: half(this.group), one: half(this.group), other: half(this.group), done: half(Math.max(1, this.parts.length)),
      light: this._texture(gl.RGBA, gl.HALF_FLOAT, gl.RGBA16F, n, n, null, { smooth: true }), leds: this._texture(gl.RGBA, gl.FLOAT, gl.RGBA16F, 20, 20, new Float32Array(1600), { mips: true }),
    };
    if (this.mesh) for (const b of [this.mesh.vertices, this.mesh.indices]) gl.deleteBuffer(b);
    this.mesh = { vertices: gl.createBuffer(), indices: gl.createBuffer(), vao: gl.createVertexArray(), count: scene.indices.length };
    gl.bindVertexArray(this.mesh.vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.mesh.vertices);
    gl.bufferData(gl.ARRAY_BUFFER, scene.vertices, gl.STATIC_DRAW);
    let at = 0;
    LAYOUT.forEach((size, i) => {
      gl.enableVertexAttribArray(i);
      gl.vertexAttribPointer(i, size, gl.FLOAT, false, scene.stride * 4, at * 4);
      at += size;
    });
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.mesh.indices);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, scene.indices, gl.STATIC_DRAW);
    this._drop(this.images);
    this.images = null;
    this._makeGlows();
    this.colours = new Float32Array(this.parts.length * 3);
    for (const l of this.lights) this.setPixels(l.id, this.pixels[l.id]?.length === l.w * l.h * 3 ? this.pixels[l.id] : new Float32Array(l.w * l.h * 3), true);
    this.work = null;
    this.bake(this.lights.map((l) => l.id));
  }

  /** The room's images (room.images, in their order), as square pictures of one size. Until they are here, surfaces have their plain colours. */
  setImages(pictures) {
    const gl = this.gl, size = pictures[0].width, target = gl.TEXTURE_2D_ARRAY, texture = gl.createTexture();
    this._drop(this.images);
    gl.bindTexture(target, texture);
    gl.texStorage3D(target, Math.floor(Math.log2(size)) + 1, gl.SRGB8_ALPHA8, size, size, pictures.length);
    pictures.forEach((picture, i) => gl.texSubImage3D(target, 0, 0, 0, i, size, size, 1, gl.RGBA, gl.UNSIGNED_BYTE, picture));
    gl.generateMipmap(target);
    gl.texParameteri(target, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    gl.texParameteri(target, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(target, gl.TEXTURE_WRAP_S, gl.MIRRORED_REPEAT); // a piece of cloth goes on without a seam
    gl.texParameteri(target, gl.TEXTURE_WRAP_T, gl.MIRRORED_REPEAT);
    const sharp = gl.getExtension("EXT_texture_filter_anisotropic");
    if (sharp) gl.texParameteri(target, sharp.TEXTURE_MAX_ANISOTROPY_EXT, Math.min(8, gl.getParameter(sharp.MAX_TEXTURE_MAX_ANISOTROPY_EXT)));
    this.images = { texture, array: true, w: size, h: size, frames: new Map() };
    this.changed = true;
  }

  /** A light was changed in place (moved, turned, another lamp): only its light is worked out again. */
  partsChanged(light) {
    partsOf(light).slice(0, this.partsOfLight[light.id].length).forEach((part, k) => (this.parts[this.partsOfLight[light.id][k]] = { light, part }));
    this._makeGlows();
    for (const l of this.lights) this.setPixels(l.id, this.pixels[l.id], true);
    this.bake([light.id]);
  }

  _makeGlows() {
    const gl = this.gl;
    for (const g of this.glows || []) {
      gl.deleteBuffer(g.buffer);
      gl.deleteVertexArray(g.vao);
      this._drop(g.pixels);
    }
    this.glows = [];
    for (const l of this.lights) {
      if (l.kind === "curtain") continue;
      let corners, area;
      if (l.kind === "spot") {
        const a = normalize(Math.abs(l.aim[1]) < 0.9 ? cross(l.aim, [0, 1, 0]) : cross(l.aim, [1, 0, 0])), b = cross(l.aim, a), r = 0.024;
        corners = [[-1, -1], [1, -1], [-1, 1], [1, 1]].map(([x, y]) => add(add(l.at, mul(a, x * r)), mul(b, y * r)));
        area = Math.PI * r * r;
      } else if (l.kind === "strip") {
        corners = [l.from, l.to, l.from, l.to].map((p) => add(p, mul(l.facing, 0.001))); // GLOW_VERTEX gives it its width
        area = length(sub(l.to, l.from)) * 0.01;
      } else {
        const lift = mul(normalize(cross(l.down, l.right)), 0.004);
        corners = [l.at, add(l.at, l.right), add(l.at, l.down), add(add(l.at, l.right), l.down)].map((p) => add(p, lift));
        area = length(l.right) * length(l.down);
      }
      const data = new Float32Array(corners.flatMap((p, i) => [...p, i & 1, i >> 1])), buffer = gl.createBuffer(), vao = gl.createVertexArray();
      gl.bindVertexArray(vao);
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 20, 0);
      gl.enableVertexAttribArray(1);
      gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 20, 12);
      // A lamp is as bright as it looks from a little beside its middle: nobody stares into it, and its halo would cover the room.
      const glow = l.kind === "spot" ? (l.lumens * candelaPerLumen(l.beam) * 0.02) / area : l.lumens / (Math.PI * area);
      this.glows.push({ light: l, buffer, vao, glow, round: l.kind === "spot", pixels: this._texture(gl.RGBA, gl.FLOAT, gl.RGBA16F, l.w, l.h, new Float32Array(l.w * l.h * 4), { smooth: true }) });
    }
  }

  /** The colours of a light: red, green and blue for each of its pixels, linear, 0 to 1. */
  setPixels(id, pixels, again = false) {
    const light = this.lights.find((l) => l.id === id), gl = this.gl, was = this.pixels[id];
    if (!light || !pixels) return;
    if (was && was !== pixels && was.length === pixels.length && !again && was.every((v, i) => v === pixels[i])) return;
    this.pixels[id] = pixels;
    for (const i of this.partsOfLight[id]) this.colours.set(partColour(this.parts[i].part, pixels), i * 3);
    const n = light.w * light.h, data = new Float32Array(n * 4);
    for (let i = 0; i < n; i++) data.set([pixels[i * 3], pixels[i * 3 + 1], pixels[i * 3 + 2], 1], i * 4);
    const t = light.kind === "curtain" ? this.maps.leds : this.glows.find((g) => g.light.id === id).pixels;
    gl.bindTexture(gl.TEXTURE_2D, t.texture);
    gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, light.w, light.h, gl.RGBA, gl.FLOAT, data);
    if (light.kind === "curtain") gl.generateMipmap(gl.TEXTURE_2D);
    this.changed = true;
  }

  // ------------------------------------------------------------ working out the light
  bake(ids) {
    const parts = ids.flatMap((id) => this.partsOfLight[id]);
    // What an earlier call had not finished is done with the new parts.
    const all = [...new Set([...parts, ...(this.work?.left || [])])];
    const total = all.reduce((sum, i) => sum + cost(QUICK) + cost(this._fine(i)), 0);
    this.work = { left: new Set(all), total, spent: 0, steps: this._bakeSteps(all) };
    this.onProgress({ share: 0 });
  }
  get baking() {
    return !!this.work;
  }

  _fine(part) {
    const { light } = this.parts[part];
    return light.show && !(light.kind === "strip" && light.facing[1] > 0.5) ? FINE : FINEST;
  }

  *_bakeSteps(all) {
    const groups = [];
    for (const quality of [FINE, FINEST]) {
      const alike = all.filter((i) => this._fine(i) === quality);
      for (let i = 0; i < alike.length; i += this.group) groups.push(alike.slice(i, i + this.group));
    }
    for (const rough of [true, false]) {
      if (this.work) this.work.rough = rough;
      for (const group of groups) {
        yield* this._bakeGroup(group, rough ? QUICK : this._fine(group[0]));
        this.changed = true;
        if (!rough) for (const p of group) this.work.left.delete(p);
      }
    }
  }

  *_bakeGroup(group, quality) {
    const gl = this.gl, m = this.maps, n = this.group;
    const rays = { uBoxes: m.boxes, uGroups: m.groups, uGroupCount: { i: this.scene.groupCount }, uPosition: m.position, uNormal: m.normal };
    const average = (k) => {
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.CONSTANT_ALPHA, gl.ONE_MINUS_CONSTANT_ALPHA);
      gl.blendColor(0, 0, 0, 1 / (k + 1));
    };
    const layers = Array.from({ length: n }, (_, k) => k);
    const direct = this._program("direct", FULL, DIRECT), trace = this._program("trace", FULL, TRACE);
    const send = this._program("gather", FULL, gather(n)), soften = this._program("blur", FULL, blur(n)), end = this._program("finish", FULL, finish(n));
    gl.disable(gl.DEPTH_TEST);
    this._into(m.direct, layers);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    for (let g = 0; g < group.length; g++) {
      const source = this._source(this.parts[group[g]]);
      for (let k = 0; k < quality.direct; k++) {
        gl.disable(gl.DEPTH_TEST);
        this._into(m.direct, [g]);
        average(k);
        this._use(direct, { ...rays, ...source, uFirst: { i: k * PER_DRAW } });
        this._cover();
        gl.disable(gl.BLEND);
        yield 1;
      }
    }
    let before = m.one, after = m.other, first = 0;
    for (let bounce = 0; bounce < quality.bounces.length; bounce++) {
      for (let k = 0; k < quality.bounces[bounce]; k++) {
        gl.disable(gl.DEPTH_TEST);
        gl.disable(gl.BLEND);
        this._into(m.hits);
        this._use(trace, { ...rays, uTable: m.table, uSource: m.source, uFirst: { i: first } });
        this._cover();
        first += 2;
        this._into(after, layers);
        average(k);
        this._use(send, { uHits: m.hits, uAlbedo: m.albedo, uDirect: m.direct, uBefore: before, uAgain: bounce ? 1 : 0 });
        this._cover();
        gl.disable(gl.BLEND);
        yield group.length / 4;
      }
      [before, after] = [after, before];
    }
    gl.disable(gl.DEPTH_TEST);
    gl.disable(gl.BLEND);
    for (let k = 0; k < quality.blur; k++) {
      this._into(after, layers);
      this._use(soften, { uPosition: m.position, uNormal: m.normal, uSource: m.source, uBefore: before, uStep: { i: 1 + k } });
      this._cover();
      [before, after] = [after, before];
    }
    this._into(m.done, layers.map((k) => group[k] ?? -1));
    this._use(end, { uNormal: m.normal, uDirect: m.direct, uBefore: before, uOwn: { floats: new Float32Array(layers.map((k) => (this.parts[group[k]]?.light.kind === "curtain" ? 1 : 0))) } });
    this._cover();
    yield 0;
  }

  /** A part of a light, as DIRECT wants it. Its power is what one lumen of white in the part's pixels sends. */
  _source({ light, part }) {
    const inside = (at, wide) => (wide ? (at <= 0 || at >= 1 ? 0.5 : 1) : 1);
    const pixels = part.sum / (inside(part.u, part.su) * inside(part.v, part.sv));
    const tent = [part.u, part.v, part.su, part.sv];
    if (light.kind === "spot") return { uKind: { i: 1 }, uAt: light.at, uFacing: light.aim, uTent: tent, uPower: light.lumens * candelaPerLumen(light.beam), uBeam: (light.beam * Math.PI) / 360, uRight: [0, 0, 0], uDown: [0, 0, 0] };
    if (light.kind === "strip") return { uKind: { i: 2 }, uAt: light.from, uRight: sub(light.to, light.from), uDown: [0, 0, 0], uFacing: light.facing, uTent: tent, uPower: (pixels * light.lumens) / light.w / Math.PI, uBeam: 1 };
    if (light.kind === "screen") return { uKind: { i: 3 }, uAt: light.at, uRight: light.right, uDown: light.down, uFacing: normalize(cross(light.down, light.right)), uTent: tent, uPower: (pixels * light.lumens) / (light.w * light.h) / Math.PI, uBeam: 1 };
    return { uKind: { i: 0 }, uAt: light.at, uRight: light.right, uDown: light.down, uFacing: [0, 0, 0], uTent: tent, uPower: pixels * this._led(light), uBeam: 1 };
  }
  /** What one LED at full white sends in every direction, in candela. */
  _led(light) {
    return (light.lumens * 765) / CURTAIN_SUM / (4 * Math.PI);
  }

  /** Go on with the light for about a frame's worth of work. */
  _workOn() {
    const gl = this.gl;
    if (this.fence) {
      const waited = gl.getSyncParameter(this.fence, gl.SYNC_STATUS) === gl.SIGNALED;
      this.waited = (this.waited || 0) + 1;
      if (!waited) return;
      gl.deleteSync(this.fence);
      this.fence = null;
      // The first, rough light comes as fast as it can; after that the picture has to stay fluent.
      this.quota = Math.min(400, Math.max(this.work.rough ? 40 : 8, this.quota * (this.waited <= 2 ? 1.5 : this.waited > 3 ? 0.7 : 1)));
      this.waited = 0;
    }
    this._advance(this.quota);
    this.fence = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
  }
  _advance(quota) {
    let spent = 0;
    while (spent < quota) {
      const step = this.work.steps.next();
      if (step.done) {
        this.work = null;
        this.changed = true;
        this.onProgress({ share: 1 });
        return;
      }
      spent += step.value;
      this.work.spent += step.value;
    }
    this.onProgress({ share: Math.min(0.99, this.work.spent / this.work.total) });
  }
  /** Finish the light at once, for tests and stills. */
  finish() {
    while (this.work) this._advance(200);
    this.gl.finish();
  }

  // ------------------------------------------------------------ a frame
  _targets() {
    const gl = this.gl, w = Math.max(2, this.canvas.width), h = Math.max(2, this.canvas.height);
    if (this.frame?.w === w && this.frame.h === h && !!this.frame.mirror === !!this.scene.mirrors.length) return this.frame;
    if (this.frame) {
      for (const t of [this.frame.flat, this.frame.mirror, ...this.frame.halos]) this._drop(t);
      for (const b of [this.frame.colour, this.frame.depth]) gl.deleteRenderbuffer(b);
      gl.deleteFramebuffer(this.frame.fbo);
    }
    const f = { w, h, fbo: gl.createFramebuffer(), colour: gl.createRenderbuffer(), depth: gl.createRenderbuffer(), halos: [] };
    const inside = this.small ? gl.R11F_G11F_B10F : gl.RGBA16F, format = this.small ? gl.RGB : gl.RGBA;
    const samples = Math.min(4, Math.max(0, ...(gl.getInternalformatParameter(gl.RENDERBUFFER, inside, gl.SAMPLES) || [0])));
    gl.bindFramebuffer(gl.FRAMEBUFFER, f.fbo);
    gl.bindRenderbuffer(gl.RENDERBUFFER, f.colour);
    gl.renderbufferStorageMultisample(gl.RENDERBUFFER, samples, inside, w, h);
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.RENDERBUFFER, f.colour);
    gl.bindRenderbuffer(gl.RENDERBUFFER, f.depth);
    gl.renderbufferStorageMultisample(gl.RENDERBUFFER, samples, gl.DEPTH_COMPONENT24, w, h);
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, f.depth);
    f.flat = this._texture(format, gl.HALF_FLOAT, inside, w, h, null, { smooth: true });
    if (this.scene.mirrors.length) f.mirror = this._texture(format, gl.HALF_FLOAT, inside, w, h);
    let [a, b] = [w, h];
    for (let i = 0; i < 6 && Math.min(a, b) > 8; i++) {
      [a, b] = [Math.max(1, a >> 1), Math.max(1, b >> 1)];
      f.halos.push(this._texture(format, gl.HALF_FLOAT, inside, a, b, null, { smooth: true }));
    }
    return (this.frame = f);
  }

  /** The light of all lamps together, in lumens: what the eye gets used to. */
  _flux() {
    let sum = 0;
    this.parts.forEach(({ light, part }, i) => {
      const seen = 0.2126 * this.colours[i * 3] + 0.7152 * this.colours[i * 3 + 1] + 0.0722 * this.colours[i * 3 + 2];
      sum += seen * part.sum * (light.kind === "curtain" ? (light.lumens * 765) / CURTAIN_SUM : light.lumens / (light.w * light.h));
    });
    return sum;
  }

  /** A normal lamp of the room, or one of the show while it waits for a song (`resting`). */
  _isLamp(light) {
    return light.kind !== "curtain" && (!light.show || (this.resting && light.kind === "spot"));
  }
  /** What the eye takes for white: the lamps of the room (not the ones of a show) lose most of their tint, as far as they light the room. */
  _white() {
    const sum = [0, 0, 0];
    this.parts.forEach(({ light, part }, i) => {
      if (!this._isLamp(light)) return;
      for (let c = 0; c < 3; c++) sum[c] += this.colours[i * 3 + c] * part.sum * (light.lumens / (light.w * light.h));
    });
    const level = 0.2126 * sum[0] + 0.7152 * sum[1] + 0.0722 * sum[2], share = this._lampShare();
    return level > 0 ? sum.map((v) => (level / Math.max(v, level * 0.05)) ** (0.85 * share)) : [1, 1, 1];
  }

  /** How much of the light comes from the normal lamps of the room, 0 to 1. */
  _lampShare() {
    let lamps = 0;
    this.parts.forEach(({ light, part }, i) => {
      if (!this._isLamp(light)) return;
      const [r, g, b] = [0, 1, 2].map((c) => this.colours[i * 3 + c]);
      lamps += (0.2126 * r + 0.7152 * g + 0.0722 * b) * part.sum * (light.lumens / (light.w * light.h));
    });
    return Math.min(1, lamps / Math.max(1e-6, this._flux()));
  }

  /** The room and its lights as `view` shows them to `eye`, before the halo. `mirror`: the one whose picture is ready. */
  _paint(f, { view, eye, fov, mirror = null }) {
    const gl = this.gl, m = this.maps, curtain = this.scene.curtain;
    gl.bindFramebuffer(gl.FRAMEBUFFER, f.fbo);
    gl.viewport(0, 0, f.w, f.h);
    gl.clearColor(0, 0, 0, 1);
    gl.enable(gl.DEPTH_TEST);
    gl.depthMask(true);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.CULL_FACE);
    const led = curtain ? { uAt: curtain.at, uRight: curtain.right, uDown: curtain.down, uLed: this._led(curtain), uLeds: m.leds } : { uAt: [0, 0, 0], uRight: [1, 0, 0], uDown: [0, 1, 0], uLed: 0, uLeds: m.leds };
    this._use(this._program("scene", SCENE_VERTEX, SCENE), { uView: view, uLight: m.light, uEye: eye, uCurtain: { i: curtain ? 1 : 0 }, uShine: { i: this.shine ? 1 : 0 }, uBoxes: m.boxes, uGroups: m.groups, uGroupCount: { i: this.scene.groupCount }, ...led, uImages: this.images || m.done, uImagesThere: { i: this.images ? 1 : 0 }, uMirror: mirror ? f.mirror : m.light, uMirrorThere: { i: mirror ? 1 : 0 }, uPlane: mirror ? [...mirror.n, mirror.far] : [0, 0, 0, 0] });
    gl.bindVertexArray(this.mesh.vao);
    gl.drawElements(gl.TRIANGLES, this.mesh.count, gl.UNSIGNED_INT, 0);
    gl.disable(gl.CULL_FACE);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    gl.depthMask(false);
    if (curtain) {
      gl.bindVertexArray(this.empty);
      // The wires only give back light: in a dark room they must not be seen. Where nothing is behind them, they get what is usual in a room of this light.
      const wires = this.scene.wires || { from: [0, 0], across: [0, 0], along: [0, 0], least: [0, 0], most: [0, 0] };
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      this._use(this._program("wire", WIRE_VERTEX, WIRE), { uView: view, uEye: eye, ...led, uLight: m.light, uFrom: wires.from, uAcross: wires.across, uAlong: wires.along, uLeast: wires.least, uMost: wires.most, uEven: this.scene.wires ? -1 : 0.02 * this._flux(), uPerMetre: f.h / 2 / Math.tan((fov * Math.PI) / 360) });
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 162, 20);
      gl.blendFunc(gl.ONE, gl.ONE);
      this._use(this._program("led", LED_VERTEX, LED), { uView: view, uEye: eye, uPixels: [f.w, f.h], uFocal: 1 / Math.tan((fov * Math.PI) / 360), ...led });
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, 400);
    }
    const glow = this._program("glow", GLOW_VERTEX, GLOW);
    for (const g of this.glows) {
      this._use(glow, { uView: view, uPixels: g.pixels, uGlow: g.glow, uRound: { i: g.round ? 1 : 0 }, uEye: eye, uAlong: g.light.kind === "strip" ? sub(g.light.to, g.light.from) : [0, 0, 0], uPoint: (0.8 * Math.tan((fov * Math.PI) / 360) * 2) / f.h });
      gl.bindVertexArray(g.vao);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
    gl.depthMask(true);
    gl.disable(gl.BLEND);
    gl.disable(gl.DEPTH_TEST);
  }
  /** What _paint has drawn, with one sample a pixel. */
  _resolve(f, into) {
    const gl = this.gl;
    this._into(into);
    gl.bindFramebuffer(gl.READ_FRAMEBUFFER, f.fbo);
    gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, into.frames.get(""));
    gl.blitFramebuffer(0, 0, f.w, f.h, 0, 0, f.w, f.h, gl.COLOR_BUFFER_BIT, gl.NEAREST);
  }

  /** Draw a frame. `camera`: {eye, look, up, fov}. `seconds`: the time since the last one. */
  draw(camera, seconds = 0) {
    if (!this.scene || this.lost) return;
    const gl = this.gl, m = this.maps, now = this._flux();
    this.eyeLight = this.eyeLight == null ? now : this.eyeLight + (now - this.eyeLight) * Math.min(1, seconds / 2.5);
    if (this.work) this._workOn();
    // A picture that would be the same as the last one is not drawn again: a paused preview costs nothing.
    const same = [...camera.eye, ...camera.look, camera.fov, this.canvas.width, this.canvas.height, this.exposure, this.adapt, this.shine, Math.round(400 * Math.log(this.eyeLight + 1))].join();
    if (!this.changed && same === this.drawn) return;
    this.drawn = same;
    gl.disable(gl.BLEND);
    gl.disable(gl.DEPTH_TEST);
    if (this.changed) {
      this.changed = false;
      this._into(m.light);
      this._use(this._program(`sum${this.parts.length}`, FULL, sumUp(this.parts.length)), { uMaps: m.done, uSource: m.source, uColour: { vectors: this.colours } });
      this._cover();
    }
    const f = this._targets(), view = times(perspective(camera.fov, f.w / f.h, 0.04, 60), lookAt(camera.eye, camera.look, camera.up || [0, 1, 0]));
    this.view = view;
    // A mirror first: the room as it is seen in it, only where it is in the picture.
    const seen = mirrorIn(this.scene.mirrors, camera, view, f.w, f.h);
    if (seen) {
      gl.enable(gl.SCISSOR_TEST);
      gl.scissor(...seen.area);
      gl.frontFace(gl.CW); // a mirror image is the other way round
      this._paint(f, { ...mirrored(camera, f.w / f.h, seen.mirror), fov: camera.fov });
      gl.frontFace(gl.CCW);
      this._resolve(f, f.mirror);
      gl.disable(gl.SCISSOR_TEST);
    }
    this._paint(f, { view, eye: camera.eye, fov: camera.fov, mirror: seen?.mirror });
    // One sample a pixel, then the halo around bright points.
    this._resolve(f, f.flat);
    const exposure = 2 ** this.exposure * (this.adapt ? 4.6 / Math.sqrt(this.eyeLight + 6) : 0.9);
    const down = this._program("down", FULL, DOWN), up = this._program("up", FULL, UP);
    let from = f.flat;
    f.halos.forEach((h, i) => {
      this._into(h);
      this._use(down, { uFrom: from, uStepSize: [1 / from.w, 1 / from.h], uFirstOne: i ? 0 : exposure * 0.02 });
      this._cover();
      from = h;
    });
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    for (let i = f.halos.length - 1; i > 0; i--) {
      this._into(f.halos[i - 1]);
      this._use(up, { uFrom: f.halos[i], uSize: [f.halos[i - 1].w, f.halos[i - 1].h], uShare: 0.55 });
      this._cover();
    }
    gl.disable(gl.BLEND);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, f.w, f.h);
    this._use(this._program("shown", FULL, SHOWN), { uFrom: f.flat, uHalo: f.halos[0] || f.flat, uSize: [f.w, f.h], uExposure: exposure, uHaloShare: 0.06, uWhite: this.adapt ? this._white() : [1, 1, 1], uRich: 1 + this.rich * (1 - this._lampShare()) });
    this._cover();
  }

  /** Where a point of the room is on the canvas, in shares of its width and height, or null behind the camera. */
  project(p) {
    if (!this.view) return null;
    const v = this.view, w = v[3] * p[0] + v[7] * p[1] + v[11] * p[2] + v[15];
    if (w <= 0.05) return null;
    return [(v[0] * p[0] + v[4] * p[1] + v[8] * p[2] + v[12]) / w / 2 + 0.5, 0.5 - (v[1] * p[0] + v[5] * p[1] + v[9] * p[2] + v[13]) / w / 2, w];
  }

  /** The light on a surface near a point, in lux: for tests, and for "how bright is it here". Reads the finished sum. */
  lux(point, normal) {
    const s = this.scene, gl = this.gl;
    let best = -1, nearest = 1e9;
    for (let i = 0; i < s.size * s.size; i++) {
      if (s.position[i * 4 + 3] < 0.5 || dot([s.normal[i * 4], s.normal[i * 4 + 1], s.normal[i * 4 + 2]], normal) < 0.99) continue;
      const d = length(sub([s.position[i * 4], s.position[i * 4 + 1], s.position[i * 4 + 2]], point));
      if (d < nearest) [nearest, best] = [d, i];
    }
    if (best < 0) return null;
    this._into(this.maps.light);
    const out = new Float32Array(4);
    gl.readPixels(best % s.size, (best / s.size) | 0, 1, 1, gl.RGBA, gl.FLOAT, out);
    return { rgb: [...out.slice(0, 3)], lux: 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2], off: nearest };
  }

  dispose() {
    this.gl.getExtension("WEBGL_lose_context")?.loseContext();
  }
}

/** The work for one part, in draws. */
function cost(quality) {
  return quality.direct + quality.bounces.reduce((a, b) => a + b, 0) / 4;
}
