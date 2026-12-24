# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
"""Regenerate src/assets/marble.jpg — the procedural black-marble slab behind the UI.

The texture is an SVG filter stack (no image sources, no third-party art):
  cloud  · low-frequency fractal noise for depth in the black base
  vein   · iso-contours of domain-warped fractal noise -> long, continuous white veins with a soft halo
  hair   · the same at higher frequency and low opacity -> fine secondary hairlines
  grain  · faint crystalline speckle (also dithers the JPEG's near-black gradients)
  sheen  · a cold radial glint, as if polished

Render (macOS):
  python3 scripts/gen_marble.py 52 > /tmp/marble.html
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" --headless=new --disable-gpu --hide-scrollbars \
      --force-device-scale-factor=2 --window-size=2400,1500 --virtual-time-budget=20000 \
      --screenshot=/tmp/marble.png file:///tmp/marble.html
  sips -Z 2400 /tmp/marble.png --out /tmp/marble-2400.png
  sips -s format jpeg -s formatOptions 70 /tmp/marble-2400.png --out src/assets/marble.jpg
"""
import sys
W,H=2400,1500
def table(n, peaks):
    v=[0.0]*n
    for pos,h,w in peaks:
        c=pos*(n-1)
        for i in range(n):
            d=abs(i-c)/w
            if d<1: v[i]=max(v[i],h*(1-d))
    return ' '.join(f'{x:.3f}' for x in v)
def svg(seed=11):
    main=table(51,[(.5,1,1.0),(.37,.42,1.0),(.62,.26,1.0)])
    hair=table(51,[(.44,1,1.0),(.57,.7,1.0)])
    return f'''<!doctype html><html><head><style>html,body{{margin:0;background:#000}}svg{{display:block}}</style></head><body>
<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
 <defs>
  <filter id="cloud" x="0" y="0" width="100%" height="100%" color-interpolation-filters="sRGB">
   <feTurbulence type="fractalNoise" baseFrequency="0.0009 0.0014" numOctaves="5" seed="{seed+4}"/>
   <feColorMatrix type="matrix" values="0 0 0 0 0.040  0 0 0 0 0.044  0 0 0 0 0.049  0.9 0 0 0 -0.30"/>
  </filter>
  <filter id="vein" x="0" y="0" width="100%" height="100%" color-interpolation-filters="sRGB">
   <feTurbulence type="fractalNoise" baseFrequency="0.0019 0.0031" numOctaves="3" seed="{seed+1}" result="w0"/>
   <feGaussianBlur in="w0" stdDeviation="3" result="warp"/>
   <feTurbulence type="fractalNoise" baseFrequency="0.00042 0.0017" numOctaves="4" seed="{seed}" result="n0"/>
   <feColorMatrix in="n0" type="matrix" values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 0 1" result="n"/>
   <feDisplacementMap in="n" in2="warp" scale="210" xChannelSelector="R" yChannelSelector="G" result="d0"/>
   <feGaussianBlur in="d0" stdDeviation="2.2" result="d"/>
   <feComponentTransfer in="d" result="c"><feFuncR type="table" tableValues="{main}"/></feComponentTransfer>
   <feColorMatrix in="c" type="matrix" values="0 0 0 0 .80  0 0 0 0 .84  0 0 0 0 .87  1 0 0 0 0" result="m0"/>
   <feComponentTransfer in="m0" result="m"><feFuncA type="gamma" amplitude=".58" exponent="2.4" offset="0"/></feComponentTransfer>
   <feGaussianBlur in="m" stdDeviation="9" result="h"/>
   <feComponentTransfer in="h" result="halo"><feFuncA type="linear" slope=".7"/></feComponentTransfer>
   <feGaussianBlur in="m" stdDeviation=".5" result="crisp"/>
   <feMerge><feMergeNode in="halo"/><feMergeNode in="crisp"/></feMerge>
  </filter>
  <filter id="hair" x="0" y="0" width="100%" height="100%" color-interpolation-filters="sRGB">
   <feTurbulence type="fractalNoise" baseFrequency="0.005 0.007" numOctaves="2" seed="{seed+7}" result="w0"/>
   <feGaussianBlur in="w0" stdDeviation="2" result="warp"/>
   <feTurbulence type="fractalNoise" baseFrequency="0.0012 0.0042" numOctaves="4" seed="{seed+9}" result="n0"/>
   <feColorMatrix in="n0" type="matrix" values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 0 1" result="n"/>
   <feDisplacementMap in="n" in2="warp" scale="90" xChannelSelector="R" yChannelSelector="G" result="d0"/>
   <feGaussianBlur in="d0" stdDeviation="1.1" result="d"/>
   <feComponentTransfer in="d"><feFuncR type="table" tableValues="{hair}"/></feComponentTransfer>
   <feColorMatrix type="matrix" values="0 0 0 0 .66  0 0 0 0 .71  0 0 0 0 .75  1 0 0 0 0"/>
   <feComponentTransfer><feFuncA type="gamma" amplitude=".2" exponent="3" offset="0"/></feComponentTransfer>
   <feGaussianBlur stdDeviation=".35"/>
  </filter>
  <filter id="grain" x="0" y="0" width="100%" height="100%" color-interpolation-filters="sRGB">
   <feTurbulence type="fractalNoise" baseFrequency=".9" numOctaves="1" seed="{seed+3}"/>
   <feColorMatrix type="matrix" values="0 0 0 0 .7  0 0 0 0 .74  0 0 0 0 .78  .09 0 0 0 -.03"/>
  </filter>
  <radialGradient id="sheen" cx="24%" cy="14%" r="90%"><stop offset="0" stop-color="#a9b8c2" stop-opacity=".075"/><stop offset=".55" stop-color="#000" stop-opacity="0"/></radialGradient>
 </defs>
 <rect width="{W}" height="{H}" fill="#050607"/>
 <rect width="{W}" height="{H}" filter="url(#cloud)"/>
 <g transform="rotate(-27 {W/2} {H/2})">
  <rect x="-800" y="-1000" width="{W+1600}" height="{H+2000}" filter="url(#hair)"/>
  <rect x="-800" y="-1000" width="{W+1600}" height="{H+2000}" filter="url(#vein)"/>
 </g>
 <rect width="{W}" height="{H}" filter="url(#grain)"/>
 <rect width="{W}" height="{H}" fill="url(#sheen)"/>
</svg></body></html>'''
seed = int(sys.argv[1]) if len(sys.argv) > 1 else 52
sys.stdout.write(svg(seed))
