import sys,struct
# map VA->file offset via ELF program headers
f=open('/tmp/claude-1000/s/901010076893/scratchpad/ctl/encore','rb').read()
phoff=struct.unpack_from('<I',f,28)[0]; phnum=struct.unpack_from('<H',f,44)[0]
seg=[]
for i in range(phnum):
    t,off,va,pa,fs,ms,fl,al=struct.unpack_from('<8I',f,phoff+32*i)
    if t==1: seg.append((va,off,fs))
def rd(va,n):
    for v,o,s in seg:
        if v<=va<v+s: return f[o+va-v:o+va-v+n]
def cstr(va):
    b=rd(va,400); return b.split(b'\0')[0].decode('latin1')
if __name__=='__main__':
    for a in sys.argv[1:]: print(a, repr(cstr(int(a,16))))
