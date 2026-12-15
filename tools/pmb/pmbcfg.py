# Parser for psApp/Panels/RPMB/*.cfg|*.tpl, field order from CRPMBBufferHandler::readConfig (0x8901e0) switch table @0x890420
import sys
F={1:'BackLightingIsActive',2:'ChopIsLocked',3:'DestinationChangeIsLocked',4:'DestinationModeTimeInIsActive',5:'HoldPresetIsActive',
6:'IDType3IsLocked',7:'LevelChangeIsLocked',8:'MonitorControlIsActive',9:'MultipleProtectIsActive',10:'MonitorOnlyIsActive',
11:'ProtectIsLocked',12:'HoldBreakawayIsEnabled',13:'SalvoIsLocked',14:'SelfProtectIsActive',15:'SourceModeTimeInIsActive',
16:'UndoIsLocked',17:'EnablePasswordIsActive',18:'DisplayAliasNames',19:'DisplayErrorCodes',20:'BackLightingBrightnessLevel',
21:'ButtonLowTallyBrightnessLevel',22:'BUTTONS[48]x(type,index,area)',23:'DefaultDestinationPageName',24:'DefaultTallyLevel(bitset)',
25:'DestinationModeTimeInValue',26:'DisplayBrightnessLevel',27:'DisplayMessagesIn10thOfSeconds',28:'DefaultDstArea',
29:'SourceModeTimeInValue',30:'KeypadSet1',31:'KeypadSet2',32:'LevelExclusionSet',33:'SalvoExclusionSet',34:'DestinationExclusionSet',
35:'AreaExclusionSet',36:'DestinationPageSet',37:'SalvoPageSet',38:'SourcePageSet',39:'AutoTally',40:'SoftLockIsActive',
41:'HardLockIsActive',42:'ProtectIsActive',43:'ForceUnlock',44:'LockProtectOverride',
45:'DstMonitor[0]',46:'DstMonitor[1]',47:'DstMonitor[2]',48:'DstMonitor[3]',49:'DstMonitor[4]',50:'DstMonitor[5]',51:'DstMonitor[6]',52:'DstMonitor[7]',
53:'KeypadLocalSourceIsActive',54:'KeypadAreas(bitset)',55:'AlphaSortRCENames',56:'KeypadSearchFilter',57:'FlashingLEDIndication',
58:'ShiftIsLatching',59:'KeypadIsDstMode',60:'QCDestination',61:'ButtonBlinkRate',62:'LevelPresetIsLatching',63:'PresetSwapIsActive',
64:'PanelGroupName',65:'BUTTONS[48]x(bus,prefix,suffix)',66:'SECONDARY[48]x(type,index,area,prefix,suffix,bus)',67:'SrcCategorySet',
68:'DefaultSrcCategory',69:'DisplayLastSalvo',70:'StoreOperatorChanges',71:'DisplayDstAreaName',72:'DisplayDstName',73:'DisplaySrcAreaName',
74:'DisplaySrcName',75:'DisplayTallyLevelName',76:'DisplayTielinePath'}
W={22:3,65:3,66:6}
def parse(path):
    tok=open(path,encoding='latin1').read().strip().split(',')
    p=0;out={}
    for f in range(1,77):
        if f in W:
            n=W[f];out[f]=[tok[p+i*n:p+i*n+n] for i in range(48)];p+=48*n
        else:
            out[f]=tok[p];p+=1
    return out,tok[p:]
if __name__=='__main__':
    o,rest=parse(sys.argv[1])
    for f in range(1,77):
        if f in W:
            print(f,F[f]);
            for i,b in enumerate(o[f]): print('   btn%2d'%(i+1),b)
        else: print(f,F[f],'=',repr(o[f]))
    print('rest',rest)
