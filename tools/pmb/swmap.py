import sys,re,struct,bisect
sys.path.insert(0,'/tmp/claude-1000/s/901010076893/scratchpad')
from str import rd
f,tbl,n,base=sys.argv[1],int(sys.argv[2],16),int(sys.argv[3]),int(sys.argv[4])
L=[l for l in open(f) if re.match(r'\s+[0-9a-f]+:',l)]
A=[int(l.split(':')[0],16) for l in L]
t=struct.unpack('<%dI'%n,rd(tbl,4*n))
for i,x in enumerate(t):
    j=bisect.bisect_left(A,x); k=bisect.bisect_left(A,min([y for y in t if y>x]+[x+0x600]))
    calls=[]
    for l in L[j:k]:
        if 'call' in l:
            s=l.split('<')[-1].rstrip('>\n')
            if not re.search(r'basic_string|strlen|^_\$_|getBuffer|size__|sscanf|^__',s):
                s=s.split('__')[0]+'::'+re.sub(r'^\d+','',s.split('__')[1])[:22] if '__' in s else s
                if s not in calls: calls.append(s)
    print(i+base, hex(x), calls[:4])
