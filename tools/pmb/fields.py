import sys,struct
sys.path.insert(0,'/tmp/claude-1000/s/901010076893/scratchpad')
from str import rd
nm={}
for l in open('/tmp/claude-1000/s/901010076893/scratchpad/enc.nm'):
    p=l.split()
    if len(p)==3: nm.setdefault(int(p[0],16),p[2])
def cs(a):
    b=rd(a,80); return b.split(b'\0')[0].decode('latin1')
def ok(a):
    try:
        n,o,t,x=struct.unpack('<4I',rd(a,16))
    except Exception: return None
    if not(0x100000<n<0x2000000) or o>0x100000: return None
    s=cs(n)
    if not s.startswith('m_'): return None
    return s,o,t,x
for name in sys.argv[1:]:
    a=[k for k,v in nm.items() if v==name or (name in v and 'rtg_' in v and v.endswith('_fields'))]
    for base in a:
        print('##',nm[base],hex(base))
        s=base
        while ok(s-16): s-=16
        while True:
            r=ok(s)
            if not r: break
            print('  +0x%x %-40s type=%s %s'%(r[1],r[0],nm.get(r[2],hex(r[2])),r[3]))
            s+=16
