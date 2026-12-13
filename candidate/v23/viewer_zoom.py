"""Pure geometry helpers: zoom about the cursor, with bounded scale."""
def zoom_geometry(old_width,old_height,new_width,new_height,scroll_x,scroll_y,cursor_x,cursor_y,viewport_width,viewport_height):
    def axis(old,new,scroll,cursor,viewport):
        old=max(1,old); new=max(1,new)
        old_margin=max(0,(viewport-old)/2); new_margin=max(0,(viewport-new)/2)
        fraction=(scroll+cursor-old_margin)/old
        return round(max(0,min(max(0,new-viewport),fraction*new+new_margin-cursor)))
    return axis(old_width,new_width,scroll_x,cursor_x,viewport_width),axis(old_height,new_height,scroll_y,cursor_y,viewport_height)
