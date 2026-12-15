import sys,struct
from str import rd,cstr
nm={}
for l in open('/tmp/claude-1000/s/901010076893/scratchpad/enc.nm'):
    p=l.split()
    if len(p)==3: nm.setdefault(int(p[0],16),p[2])
def dump(a,n=40):
    for i in range(n):
        nmp,off,typ,x=struct.unpack('<4I',rd(a+16*i,16))
        try: s=cstr(nmp)
        except Exception: break
        if not s or not s.isprintable() or off>0x10000: break
        print(f'  {off:#06x} {s:30s} {nm.get(typ,hex(typ))}')
for x in sys.argv[1:]:
    a=int(x,16); print(x,nm.get(a,'')); dump(a)
