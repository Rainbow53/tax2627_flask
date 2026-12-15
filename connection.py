<<<<<<< HEAD
"""Database connection. Credentials come from environment variables,
never from the source code."""
import os

import pymysql


'''
def get_connection():
    return pymysql.connect(
        host=os.environ.get("DB_HOST", "localhost"),
        port=int(os.environ.get("DB_PORT", "3306")),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        database=os.environ["DB_NAME"],
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=8,
        read_timeout=15,
        write_timeout=15,
    )
'''
    
import pymysql

def get_connection():
    return pymysql.connect(
       host="b684u2oh6br0tri8edht-mysql.services.clever-cloud.com",
       user="u5t7k32cf43p88ci",
       database="b684u2oh6br0tri8edht",
       password="kIuENsSvvrhkEHW8jlUy",
       port=3306,
       cursorclass=pymysql.cursors.DictCursor)

#       ssl={"ssl": True},
>>>>>>> 1c3d13b7a4ced97d2ad52faefd4c3e00a49fbc69
