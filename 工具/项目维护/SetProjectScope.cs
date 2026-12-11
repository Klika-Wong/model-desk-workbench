// Compiled with an immutable ApprovedScope class listing this enrollment's exact targets.
using System;
using System.IO;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using Microsoft.Win32.SafeHandles;

class SetProjectScope {
    [StructLayout(LayoutKind.Sequential)]
    struct FileInfo {
        public uint Attributes;
        public System.Runtime.InteropServices.ComTypes.FILETIME Created, Accessed, Written;
        public uint Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
    }
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern SafeFileHandle CreateFile(string path, uint access, uint share, IntPtr security, uint disposition, uint flags, IntPtr template);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern uint GetFinalPathNameByHandle(SafeFileHandle handle, StringBuilder path, uint size, uint flags);
    [DllImport("kernel32.dll",SetLastError=true)]
    static extern bool GetFileInformationByHandle(SafeFileHandle handle, out FileInfo info);
    [DllImport("advapi32.dll",SetLastError=true)]
    static extern bool GetKernelObjectSecurity(SafeFileHandle handle, uint info, byte[] descriptor, uint size, out uint needed);
    [DllImport("advapi32.dll",SetLastError=true)]
    static extern bool SetKernelObjectSecurity(SafeFileHandle handle, uint info, byte[] descriptor);
    class Target {
        public SafeFileHandle Handle;
        public byte[] Before, After;
    }
    static void Check(bool result) {
        if (!result) throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
    }
    static Target Prepare(string path, SecurityIdentifier sid, bool directory) {
        // Hold the exact object through commit. Never traverse a reparse point or grant a shared file.
        var h=CreateFile(path, 0x60080, 1, IntPtr.Zero, 3, 0x02200000, IntPtr.Zero);
        try {
            Check(!h.IsInvalid);
            var final=new StringBuilder(32768);
            uint len=GetFinalPathNameByHandle(h, final, (uint)final.Capacity, 0);
            if (len==0 || len>=final.Capacity || !String.Equals(final.ToString(), @"\\?\"+path,StringComparison.OrdinalIgnoreCase))
                throw new IOException("Path identity changed");
            FileInfo info; Check(GetFileInformationByHandle(h,out info));
            if ((info.Attributes & 1024)!=0 || ((info.Attributes & 16)!=0)!=directory || (!directory && info.Links!=1))
                throw new IOException("Ineligible filesystem object");
            uint needed;
            GetKernelObjectSecurity(h,4,null,0,out needed);
            if (needed==0) throw new IOException("Missing security descriptor");
            byte[] before=new byte[needed];
            Check(GetKernelObjectSecurity(h,4,before,needed,out needed));
            var sd=new RawSecurityDescriptor(before,0);
            var acl=sd.DiscretionaryAcl;
            if (acl==null) throw new IOException("Missing DACL");
            int pos=0;
            while(pos<acl.Count && (acl[pos].AceFlags & AceFlags.Inherited)==0) {
                var prior=acl[pos] as QualifiedAce;
                if(prior!=null && prior.SecurityIdentifier.Equals(sid))
                    throw new IOException("Scope already configured");
                pos++;
            }
            // No DELETE_CHILD or DELETE on existing directories. Each eligible file has Modify.
            acl.InsertAce(pos++,new CommonAce(AceFlags.None,AceQualifier.AccessAllowed,directory?0x1201bf:0x1301bf,sid,false,null));
            if(directory) acl.InsertAce(pos,new CommonAce(AceFlags.ContainerInherit|AceFlags.ObjectInherit|AceFlags.InheritOnly,
                AceQualifier.AccessAllowed,0x1301bf,sid,false,null));
            byte[] after=new byte[sd.BinaryLength];sd.GetBinaryForm(after,0);
            return new Target{Handle=h,Before=before,After=after};
        } catch {h.Dispose();throw;}
    }
    public static int Main() {
        var targets=new List<Target>(); int changed=0;
        try {
            string root=Path.GetFullPath(ApprovedScope.Root);
            var sid=new SecurityIdentifier(ApprovedScope.Sid);
            if(!sid.Value.StartsWith("S-1-15-2-",StringComparison.Ordinal)) return 2;
            var unique=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach(string item in ApprovedScope.Items) {
                bool dir=item[0]=='D';
                string rel=item.Substring(1);
                string path=rel==""?root:Path.GetFullPath(Path.Combine(root,rel));
                if(!unique.Add(path) || (path!=root && !path.StartsWith(root+"\\",StringComparison.OrdinalIgnoreCase))) return 3;
                foreach(string part in rel.Split('\\'))
                    if(part.Equals(".git",StringComparison.OrdinalIgnoreCase) || part.IndexOf(':')>=0) return 4;
                // Parents precede descendants and stay locked for the entire operation.
                if(path!=root && !unique.Contains(Path.GetDirectoryName(path))) return 5;
                targets.Add(Prepare(path,sid,dir));
            }
            foreach(var t in targets) {
                // SetKernelObjectSecurity addresses the open object only. Unlike
                // SetNamedSecurityInfo it does not recursively propagate to existing children.
                Check(SetKernelObjectSecurity(t.Handle,4,t.After));changed++;
            }
            return 0;
        } catch {
            bool restored=true;
            for(int i=changed-1;i>=0;i--) restored &= SetKernelObjectSecurity(targets[i].Handle,4,targets[i].Before);
            return restored?20:21;
        } finally { foreach(var t in targets)t.Handle.Dispose(); }
    }
}

