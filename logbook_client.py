"""SQL logbook evidence and transactional void-and-replace repair publication."""
from contextlib import contextmanager
import getpass
import json
import os
from pathlib import Path
import re
import stat


def password_for(config):
    value=os.environ.get('NCI_LOGBOOK_PASSWORD')
    if value:return value
    path=Path(config['password_file']).expanduser() if config.get('password_file') else Path.home()/'.logbookpw'
    if path.exists():
        info=path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)&0o022:
            raise ValueError('Logbook password file must be a regular file owned by this user and not writable by others')
        value=path.read_text().rstrip('\r\n')
        if not value or '\n' in value or '\r' in value:raise ValueError('Logbook password file must contain one nonempty password line')
        return value
    if config.get('credentials_file'):
        path=Path(config['credentials_file']).expanduser()
        info=path.stat()
        if info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)&0o077:
            raise ValueError('Logbook credential file must be owned by this user with mode 600 or 400')
        value=json.loads(path.read_text())['password']
        if value:return value
    return getpass.getpass('Logbook password: ')


@contextmanager
def connect(config,password,readonly=True):
    import pyodbc
    driver=config.get('driver')
    if not driver:
        driver=next((d for d in pyodbc.drivers() if 'freetds' in d.lower()),None)
        if not driver:
            driver=next((p for p in ['/usr/lib/x86_64-linux-gnu/odbc/libtdsodbc.so',
                                     '/usr/lib64/libtdsodbc.so','/opt/homebrew/lib/libtdsodbc.so']
                         if Path(p).exists()),None)
        if not driver:raise ValueError('FreeTDS ODBC driver not found; install tdsodbc or supply its driver path')
    escaped=password.replace('}', '}}')
    connection=pyodbc.connect(
        f'DRIVER={{{driver}}};SERVER={config.get("server","red.psfc.mit.edu")};'
        f'PORT={config.get("port",1433)};DATABASE=logbook;'
        f'UID={config.get("user","jas")};PWD={{'+escaped+'};TDS_Version=7.3;'
        'APP=NCI recovery;',autocommit=False,timeout=15,attrs_before={101:1 if readonly else 0})
    del escaped
    connection.timeout=60
    try:
        yield connection
    finally:
        connection.rollback()
        connection.close()


def ensure_topic(cursor):
    """Inspect the live schema, then add the topic only when missing."""
    cursor.execute("SELECT [COLUMN_NAME],[DATA_TYPE],[CHARACTER_MAXIMUM_LENGTH],[IS_NULLABLE],[COLUMN_DEFAULT],"
                   "COLUMNPROPERTY(OBJECT_ID('dbo.TOPICS'),[COLUMN_NAME],'IsIdentity') "
                   "FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA='dbo' AND TABLE_NAME='TOPICS'")
    columns={row[0].upper():row for row in cursor.fetchall()}
    if 'TOPIC' not in columns or 'BRIEF' not in columns:
        raise ValueError('Unexpected dbo.TOPICS schema: TOPIC and BRIEF columns are required')
    for name in ('TOPIC','BRIEF'):
        row=columns[name]
        if row[1].lower() not in ('varchar','nvarchar','char','nchar','text','ntext'):
            raise ValueError('Unexpected dbo.TOPICS text column type: '+name)
    length=columns['TOPIC'][2]
    if length not in (None,-1) and length<len('DATA_REPAIR'):
        raise ValueError('TOPICS.TOPIC is too short for DATA_REPAIR')
    cursor.execute('SELECT [TOPIC] FROM [dbo].[TOPICS] WITH (UPDLOCK,HOLDLOCK) WHERE [TOPIC]=?','DATA_REPAIR')
    if cursor.fetchone():return False
    unsupported=[name for name,row in columns.items() if name not in ('TOPIC','BRIEF')
                 and row[3]=='NO' and row[4] is None and not row[5]]
    if unsupported:raise ValueError('TOPICS has unsupported required columns: '+', '.join(unsupported))
    brief='Reconstructed shot metadata; caveats and opt-in access'
    length=columns['BRIEF'][2]
    if length not in (None,-1):brief=brief[:length]
    cursor.execute('INSERT INTO [dbo].[TOPICS] ([TOPIC],[BRIEF]) VALUES (?,?)','DATA_REPAIR',brief)
    return True


def repair_entry(topic,text,tree,shot):
    """Recognize generated repair notes across topics, keeping other trees intact."""
    header=re.match(r'PROPOSED RESTORATION: ([a-z][a-z0-9_]*) shot ([0-9]+)(?:\s|$)',text or '',re.I)
    if header:
        return int(header[2])==shot and (tree is None or header[1].lower()==tree.lower())
    return (topic or '').strip().upper()=='DATA_REPAIR'


def post(connection,run,shot,text,guid,*,tree=None,previous=None):
    """Void prior repair notes and insert the new one in a single transaction.

    Persist the new GUID/body before calling. A retry returns the same active
    entry without touching later notes. A legacy DBKEY/GUID receipt identifies
    its predecessor regardless of topic; other candidates must be repair notes.
    """
    try:
        cursor=connection.cursor()
        # Lock the topic first in every publisher, then the submission and shot.
        # Locks survive until commit, including when no predecessor exists yet.
        ensure_topic(cursor)
        cursor.execute('SELECT [DBKEY],[RUN],[SHOT],CAST([TEXT] AS VARCHAR(MAX)),[VOIDED] '
                       'FROM [dbo].[ENTRIES] WITH (UPDLOCK,HOLDLOCK) WHERE [GUID]=CONVERT(uniqueidentifier,?)',guid)
        old=cursor.fetchone()
        if old:
            if old[1]!=run or old[2]!=shot or old[3]!=text:
                raise ValueError('Existing submission GUID has different run/shot/text; refusing to publish')
            if old[4] is not None:
                raise ValueError('Existing submission GUID has been voided; refusing to publish a superseded repair')
            connection.commit()
            return old[0]
        if previous:
            cursor.execute('SELECT [DBKEY],[SHOT],CONVERT(VARCHAR(36),[GUID]) FROM [dbo].[ENTRIES] '
                           'WITH (UPDLOCK,HOLDLOCK) WHERE [DBKEY]=?',previous['dbkey'])
            prior=cursor.fetchone()
            if not prior or prior[1]!=shot or str(prior[2]).lower()!=previous['guid'].lower():
                raise ValueError('Previous logbook receipt does not match this shot and GUID; refusing to void')
        cursor.execute('SELECT [DBKEY],[TOPIC],CAST([TEXT] AS VARCHAR(MAX)) FROM [dbo].[ENTRIES] '
                       'WITH (UPDLOCK,HOLDLOCK) WHERE [SHOT]=? AND [VOIDED] IS NULL ORDER BY [DBKEY]',shot)
        predecessors=[row[0] for row in cursor.fetchall()
                      if (previous and row[0]==previous['dbkey']) or repair_entry(row[1],row[2],tree,shot)]
        for key in predecessors:
            cursor.execute('UPDATE [dbo].[ENTRIES] SET [VOIDED]=CURRENT_TIMESTAMP '
                           'WHERE [DBKEY]=? AND [SHOT]=? AND [VOIDED] IS NULL',key,shot)
        cursor.execute('INSERT INTO [dbo].[ENTRIES] ([USERNAME],[ENTERED],[RUN],[SHOT],[TOPIC],[TEXT],[GUID]) '
                       'VALUES (SUSER_SNAME(),CURRENT_TIMESTAMP,?,?,?,?,CONVERT(uniqueidentifier,?))',run,shot,'DATA_REPAIR',text,guid)
        cursor.execute('SELECT [DBKEY] FROM [dbo].[ENTRIES] WHERE [GUID]=CONVERT(uniqueidentifier,?)',guid)
        row=cursor.fetchone()
        if not row:raise RuntimeError('Inserted logbook entry was not visible by its GUID')
        connection.commit()
        return row[0]
    except Exception:
        connection.rollback()
        raise
