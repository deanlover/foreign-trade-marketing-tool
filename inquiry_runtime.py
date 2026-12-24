"""Local adapter deployed separately on each service. No fallback to environment or browser credentials."""
from pathlib import Path
import base64,json,re,logging

DIRECTORY=Path('C:/ProgramData/WorkbenchBridge')

def secret(ref):
    # Explicit Windows backend only. No interactive or plaintext fallback.
    from keyring.backends.Windows import WinVaultKeyring
    return WinVaultKeyring().get_password('WorkbenchBridge',ref)

def identifier(value):
    if not isinstance(value,str) or not re.fullmatch('[A-Za-z0-9_.:-]{1,100}',value):
        raise ValueError('标识不合规')
    return value

def local(role):
    path=DIRECTORY/(role+'.json')
    if path.resolve(strict=True)!=path or path.stat().st_size>1048576:raise ValueError('本机配置无效')
    def unique(pairs):
        result=dict(pairs)
        if len(result)!=len(pairs):raise ValueError('重复字段')
        return result
    return json.loads(path.read_text('utf-8-sig'),object_pairs_hook=unique)

def host(value):
    if not isinstance(value,str) or not re.fullmatch('[A-Za-z0-9.-]+',value) or value.endswith('.invalid'):
        raise ValueError('需要指定可信主机')
    return value

def bridge(role,identities,load=local,resolve=secret):
    try:
        cfg=load(role)
        if cfg.get('enabled') is not True:return None
        mode=cfg.get('scope_mode','strict_pairs')
        if mode not in ('strict_pairs','all_eligible'):return None
        shared=mode=='all_eligible'
        if shared and role=='marketing' and cfg.get('host')!='127.0.0.1':return None
        source=identifier(cfg['instance'])
        seen,refs=set(),set()
        def signing(ref):
            if identifier(ref).casefold() in refs:raise ValueError('重复引用')
            refs.add(ref.casefold())
            key=base64.b64decode(resolve(ref),validate=True)
            if len(key)<32 or key in seen:raise ValueError('签名配置无效')
            seen.add(key)
            return key
        service=signing(cfg['service_ref'])
        owners,grants,employees={},{},{}
        if not isinstance(cfg['staff'],list):return None
        for rec in cfg['staff']:
            actor=identifier(rec['actor'])
            if actor not in identities or actor in employees:return None
            key=signing(rec['key_ref'])
            if shared:
                if rec.get('pairs') not in (None,[]):return None
                grants[actor]='all_eligible'
                employees[actor]=key
                continue
            if not isinstance(rec['pairs'],list):return None
            pairs=set()
            for pair in rec['pairs']:
                if not isinstance(pair,list) or len(pair)!=2 or not all(type(i)==int and i>0 for i in pair):return None
                pairs.add(tuple(pair))
            if not pairs:return None
            grants[actor]=frozenset(pairs)
            employees[actor]=key
            if role=='marketing':
                owner=rec['owner']
                if not isinstance(owner,str) or not owner.strip() or owner in owners.values():return None
                owners[actor]=owner
        if not employees:return None
        if role=='marketing':
            labels=list(identities.values())
            if len(set(labels))!=len(labels):return None
            return dict(scope_mode=mode,instance=source,host=host(cfg['host']),service_key=service,owners=owners,
                        employees={identities[k]:(k,v) for k,v in employees.items()},grants=grants)
        if role=='receiver':return {source:(service,employees,grants)}
    except FileNotFoundError:
        return None
    except Exception as exc:
        logging.getLogger(__name__).warning('交接配置不可用 (%s)',type(exc).__name__)
        return None

def website(staff,load=local,resolve=secret):
    try:
        cfg=load('website')
        if cfg.get('enabled') is not True or cfg['owner'] not in staff:return None
        ref=identifier(cfg['credential_ref'])
        size=cfg.get('size',50)
        if type(size)!=int or not 1<=size<=100:return None
        def authorization(name):
            if name!=ref:raise PermissionError('引用无效')
            token=resolve(ref)
            if not isinstance(token,str) or not re.fullmatch(r'Basic [A-Za-z0-9+/]+=*',token):
                raise PermissionError('只读身份未配置')
            return token
        authorization(ref)
        return dict(enabled=True,instance=identifier(cfg['instance']),owner=cfg['owner'],
                    host=host(cfg['host']),size=size,resolve=authorization,credential_ref=ref)
    except FileNotFoundError:
        return None
    except Exception as exc:
        logging.getLogger(__name__).warning('交接配置不可用 (%s)',type(exc).__name__)
        return None
